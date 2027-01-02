/* AeroPattern Main SPA Controller */
(() => {
  const { esc, showToast, sourceBadge, gradeBadge, weekdayFromIso, renderMarkdown } = window.AeroUI;

  const state = {
    activeTab: "flight",
    includeDemo: false,
    currentFlight: "",
    currentReg: "B-2002",
    pendingImportRecords: [],
    pendingImportSource: "manual_import",
    selectedImageFile: null,
    chatHistory: [],
  };

  // ==================== Boot ====================
  let initialMetadata;

  // A user can start a query before /api/settings returns. Fetch in parallel,
  // then render once the model names are available (or settings failed).
  async function withAircraftNames(request) {
    const [result] = await Promise.all([request, initialMetadata]);
    return result;
  }

  async function init() {
    AeroLibrary.init((fn, leg) => searchFlight(fn, true, leg), reg => {
      jumpToRegistration(reg);
      window.scrollTo(0, 0);
    }, showToast);
    document.getElementById("openArchive").onclick = () => {
      switchTab("liveries");
      window.scrollTo(0, 0);
    };
    window.AeroUI.initTheme();
    document.getElementById("globalIncludeDemo").checked = state.includeDemo;
    bindEvents();
    initialMetadata = loadSettingsAndMeta();
    await initialMetadata;
    await loadAuthStatus();
    setInterval(refreshAfterSync, 60000);
    document.addEventListener("visibilitychange", refreshAfterSync);
    const params = new URLSearchParams(location.search);
    const initial = (params.get("flight") || "").toUpperCase();
    const selected = !state.currentFlight && /^[A-Z0-9]{2,12}$/.test(initial) ? initial : "";
    const origin = (params.get("from") || "").toUpperCase();
    const destination = (params.get("to") || "").toUpperCase();
    const leg = selected && /^[A-Z]{3}$/.test(origin) && /^[A-Z]{3}$/.test(destination)
      ? {origin, destination} : null;
    const preferred = state.currentFlight || selected || AeroLibrary.latest();
    // Start the selected flight before the secondary panels. Only request
    // the popularity ranking when it is needed for the initial suggestion.
    const [flightsData] = await Promise.all([
      preferred || queryVersion ? null : loadPopularFlights(),
      preferred && !queryVersion ? searchFlight(preferred, false, leg) : null,
      loadPopularRoutes(),
      loadSpecialLiveries(),
      loadWatchlist(),
    ]);
    if (queryVersion) return;
    const firstFlight = flightsData?.flights?.[0]?.flight_no;
    if (firstFlight) {
      await searchFlight(firstFlight, false);
    } else {
      document.getElementById("flightResultContainer").innerHTML = `
        <div class="card empty-state">
          <h3>本地库目前暂无真实航班记录</h3>
          <p>点击右上角「🌐 实时扫频抓真数据」即可立刻从免费 ADS-B 雷达抓取当前真实在飞航班！</p>
        </div>`;
    }
  }

  let lastSyncCheck = "";
  async function refreshAfterSync() {
    if (document.hidden) return;
    try {
      const res = await fetch("/api/watchlist/cloud-status", { cache: "no-store" });
      if (!res.ok) return;
      const sync = (await res.json()).auto_sync;
      if (!sync?.checked || sync.checked === lastSyncCheck) return;
      lastSyncCheck = sync.checked;
      if (state.activeTab === "collect") await loadWatchlist();
      if (!sync.ok) return;
      await Promise.all([refreshStatsPill(), loadPopularFlights(), loadPopularRoutes()]);
      if (document.activeElement?.matches("input,textarea,select")) return;
      if (state.activeTab === "flight" && state.currentFlight &&
          document.getElementById("flightInput").value === state.currentFlight) {
        await searchFlight(state.currentFlight);
      } else if (state.activeTab === "route" && document.getElementById("routeAiBox").classList.contains("hidden")) {
        await runRouteCompare();
      }
    } catch { /* Retry on the next check after the local server becomes available. */ }
  }

  function bindEvents() {
    // Auth Modal bindings
    let authMode = "login";
    const openAuthModal = () => {
      document.getElementById("authErrorBox").classList.add("hidden");
      document.getElementById("authModalBackdrop").classList.remove("hidden");
    };
    const closeAuthModal = () => document.getElementById("authModalBackdrop").classList.add("hidden");
    document.getElementById("btnOpenAuth").addEventListener("click", openAuthModal);
    document.getElementById("btnCloseAuthModal").addEventListener("click", closeAuthModal);
    document.getElementById("authModalBackdrop").addEventListener("click", (e) => {
      if (e.target.id === "authModalBackdrop") closeAuthModal();
    });
    document.querySelectorAll("[data-auth-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        authMode = btn.dataset.authMode;
        document.querySelectorAll("[data-auth-mode]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById("btnSubmitAuth").textContent = authMode === "register" ? "注册并登录" : "登录";
        document.getElementById("authPasswordRules").classList.toggle("hidden", authMode !== "register");
        document.getElementById("authErrorBox").classList.add("hidden");
      });
    });
    document.getElementById("authPassword").addEventListener("input", (e) => {
      const pw = e.target.value || "";
      const okLen = pw.length >= 8 && pw.length <= 15;
      const okAlpha = /[A-Za-z]/.test(pw);
      const okDigit = /\d/.test(pw);
      const setRule = (id, ok, txt) => {
        const el = document.getElementById(id);
        el.classList.toggle("ok", ok);
        el.textContent = (ok ? "✓ " : "○ ") + txt;
      };
      setRule("ruleLen", okLen, "8–15 位");
      setRule("ruleAlpha", okAlpha, "含英文字母");
      setRule("ruleDigit", okDigit, "含数字");
    });
    document.getElementById("btnSubmitAuth").addEventListener("click", async () => {
      const username = document.getElementById("authUsername").value.trim();
      const password = document.getElementById("authPassword").value;
      const errBox = document.getElementById("authErrorBox");
      errBox.classList.add("hidden");
      if (authMode === "register" && !/^(?=.*[A-Za-z])(?=.*\d).{8,15}$/.test(password)) {
        errBox.textContent = "密码必须为 8–15 位，且至少包含 1 个英文字母和 1 个数字";
        errBox.classList.remove("hidden");
        return;
      }
      const btn = document.getElementById("btnSubmitAuth");
      btn.disabled = true;
      try {
        const res =
          authMode === "register"
            ? await window.AeroAPI.registerAuth(username, password)
            : await window.AeroAPI.loginAuth(username, password);
        if (!res.ok) {
          errBox.textContent = res.error || "操作失败";
          errBox.classList.remove("hidden");
          return;
        }
        document.getElementById("authPassword").value = "";
        showToast(authMode === "register" ? `注册成功，欢迎 ${res.user.username}！` : `欢迎回来，${res.user.username}！已同步共享 API Key`, "success");
        await loadAuthStatus();
        await loadSettingsAndMeta();
        closeAuthModal();
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      } finally {
        btn.disabled = false;
      }
    });
    document.getElementById("btnLogoutAccount").addEventListener("click", async () => {
      await window.AeroAPI.logoutAuth();
      showToast("已退出当前账号", "info");
      await loadAuthStatus();
    });
    document.getElementById("btnSyncAccountVault").addEventListener("click", async () => {
      const res = await window.AeroAPI.syncAuthVault();
      if (res.ok) {
        showToast(res.message || "账号共享 API Key 已同步！", "success");
        await loadSettingsAndMeta();
      } else {
        showToast(res.error || "同步失败", "error");
      }
    });

    // Top bar one-click cloud sync & regional sweep
    document.getElementById("topSyncCloudBtn").addEventListener("click", () => handleSyncCloud("topSyncCloudBtn"));
    document.getElementById("topSweepBtn").addEventListener("click", () => handleRegionalSweep("topSweepBtn"));

    // Theme toggle
    document.getElementById("themeToggleBtn").addEventListener("click", () => {
      const next = window.AeroUI.getTheme() === "dark" ? "light" : "dark";
      window.AeroUI.applyTheme(next);
      window.AeroCharts.rethemeAll();
    });

    // Global demo toggle
    document.getElementById("globalIncludeDemo").addEventListener("change", async (e) => {
      state.includeDemo = e.target.checked;
      await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      if (state.activeTab === "flight") await searchFlight(state.currentFlight);
      if (state.activeTab === "route") await runRouteCompare();
      if (state.activeTab === "aircraft") await searchRegistration(state.currentReg);
    });

    // Brand click -> home
    document.getElementById("brandHome").addEventListener("click", () => switchTab("flight"));

    // Main Tabs
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Subtabs in Tab 4
    document.querySelectorAll(".subtab").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".subtab").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".subtab-pane").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`subtab-${btn.dataset.subtab}`).classList.add("active");
      });
    });

    // Tab 1: Flight search
    document.getElementById("btnSearchFlight").addEventListener("click", () => {
      searchFlight(document.getElementById("flightInput").value, true);
    });
    document.getElementById("flightInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") searchFlight(e.target.value, true);
    });
    document.getElementById("flightDays").addEventListener("change", () => {
      searchFlight(document.getElementById("flightInput").value);
    });
    document.getElementById("btnProbeFlightLive").addEventListener("click", probeCurrentFlightLive);
    document.getElementById("btnWatchFlight").addEventListener("click", async () => {
      const fn = document.getElementById("flightInput").value.trim().toUpperCase();
      if (!fn) return showToast("请先输入航班号", "error");
      try {
        await window.AeroAPI.addWatchlist({ watch_type: "flight", target_value: fn, label: `${fn} 自动蹲守` });
        showToast(`已将 ${fn} 加入每日蹲守关注清单`, "success");
        await loadWatchlist();
        await refreshStatsPill();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Tab 2: Route comparison
    document.getElementById("btnCompareRoute").addEventListener("click", runRouteCompare);
    document.getElementById("btnSwapRoute").addEventListener("click", () => {
      const o = document.getElementById("routeOrigin");
      const d = document.getElementById("routeDest");
      const tmp = o.value;
      o.value = d.value;
      d.value = tmp;
      runRouteCompare();
    });
    document.getElementById("btnAiRoute").addEventListener("click", runRouteAI);

    // Tab 3: Registration lookup
    document.getElementById("btnSearchReg").addEventListener("click", () => {
      searchRegistration(document.getElementById("regInput").value);
    });
    document.getElementById("regInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") searchRegistration(e.target.value);
    });
    document.getElementById("btnProbeRegLive").addEventListener("click", probeCurrentRegLive);
    document.getElementById("btnWatchReg").addEventListener("click", async () => {
      const reg = document.getElementById("regInput").value.trim().toUpperCase();
      if (!reg) return showToast("请先输入飞机注册号", "error");
      try {
        await window.AeroAPI.addWatchlist({ watch_type: "registration", target_value: reg, label: `追踪机号 ${reg}` });
        showToast(`已将机号 ${reg} 加入每日蹲守关注清单`, "success");
        await loadWatchlist();
        await refreshStatsPill();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Tab 4: Watchlist & Collector
    document.getElementById("btnAddWatch").addEventListener("click", handleAddWatch);
    document.getElementById("btnCollectNow").addEventListener("click", handleCollectNow);
    document.getElementById("btnSweepRegional").addEventListener("click", () => handleRegionalSweep("btnSweepRegional"));
    document.getElementById("btnSyncCloud").addEventListener("click", () => handleSyncCloud("btnSyncCloud"));
    document.getElementById("btnExportCloudWatch").addEventListener("click", async () => {
      try {
        const res = await window.AeroAPI.exportCloudWatchlist();
        showToast(`已将 ${res.watchlist_count} 个关注目标写入 cloud_data/watchlist.json`, "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Tab 4: Importer
    document.getElementById("btnFillImportSample").addEventListener("click", () => {
      document.getElementById("impDefaultFlight").value = "MU5101";
      document.getElementById("impDefaultOrigin").value = "SHA";
      document.getElementById("impDefaultDest").value = "PEK";
      document.getElementById("impRawText").value = [
        "2026-12-19 MU5101 SHA-PEK A359 B-304D",
        "18 Dec 2026 | SHA -> PEK | A350-900 (B-305X)",
        "12月17日 MU5101 777-300ER B-2001",
      ].join("\n");
    });
    document.getElementById("btnParseText").addEventListener("click", handleParseText);
    document.getElementById("btnCommitImport").addEventListener("click", handleCommitImport);

    // Image Upload / Drag & Drop / Ctrl+V Paste
    const imgFileInput = document.getElementById("impImgFile");
    const dropzone = document.getElementById("imgPreviewDrop");
    imgFileInput.addEventListener("change", (e) => {
      if (e.target.files?.[0]) setSelectedImage(e.target.files[0]);
    });
    dropzone.addEventListener("click", () => imgFileInput.click());
    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "var(--accent)";
    });
    dropzone.addEventListener("dragleave", () => {
      dropzone.style.borderColor = "";
    });
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "";
      if (e.dataTransfer.files?.[0]) setSelectedImage(e.dataTransfer.files[0]);
    });
    document.addEventListener("paste", (e) => {
      if (state.activeTab !== "collect") return;
      const items = e.clipboardData?.items || [];
      for (const it of items) {
        if (it.type.startsWith("image/")) {
          const f = it.getAsFile();
          if (f) {
            setSelectedImage(f);
            showToast("已从剪贴板粘贴截图，点击「Gemini 识图解析」即可提取", "info");
          }
          break;
        }
      }
    });
    document.getElementById("btnParseImage").addEventListener("click", handleParseImage);

    // DB management
    document.getElementById("btnPruneOld").addEventListener("click", async () => {
      const days = Number(document.getElementById("setRetentionDays")?.value ?? 30);
      if (days <= 0) return showToast("当前设置为永久保留（0天），请先在设置中填写大于 0 的保留天数", "info");
      const res = await window.AeroAPI.pruneOld(days);
      showToast(`清理完成：已删除 ${days} 天前航班记录 ${res.deleted_flights} 条、旧日志 ${res.deleted_logs} 条`, "success");
      updateStatsUI(res.stats);
      await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      await searchFlight(state.currentFlight);
    });
    document.getElementById("btnClearDemo").addEventListener("click", async () => {
      if (!confirm("确定清空所有「示例演示」航班记录吗？您自己采集和导入的真实记录会完整保留。")) return;
      const res = await window.AeroAPI.clearDemo();
      showToast(`已清空 ${res.deleted} 条示例记录`, "success");
      updateStatsUI(res.stats);
      await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      await searchFlight(state.currentFlight);
    });
    document.getElementById("btnRestoreDemo").addEventListener("click", async () => {
      const res = await window.AeroAPI.restoreDemo();
      showToast(`已恢复 ${res.demo_flights_seeded} 条示例演示记录`, "success");
      updateStatsUI(res.stats);
      await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      await searchFlight(state.currentFlight);
    });

    // Tab 5: AI Chat & Settings
    document.getElementById("btnSendChat").addEventListener("click", sendChatMessage);
    document.getElementById("chatInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") sendChatMessage();
    });
    document.getElementById("btnClearChat").addEventListener("click", () => {
      state.chatHistory = [];
      document.getElementById("chatMessages").innerHTML = `
        <div class="chat-bubble assistant">
          <div class="chat-meta">AeroPattern AI 顾问</div>
          <div>对话已清空，欢迎继续向我咨询任意航班、航线宽体率或彩绘机规律！</div>
        </div>`;
    });
    document.querySelectorAll(".chat-prompt-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("chatInput").value = btn.textContent;
        sendChatMessage();
      });
    });

    document.getElementById("btnSaveSettings").addEventListener("click", handleSaveSettings);
    document.querySelectorAll("[data-test-provider]").forEach((btn) => {
      btn.addEventListener("click", () => handleTestProvider(btn.dataset.testProvider, btn));
    });
  }

  async function switchTab(tabName) {
    state.activeTab = tabName;
    if (tabName === "liveries") AeroLibrary.open();
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `panel-${tabName}`);
    });
    if (tabName === "route") {
      await runRouteCompare();
    } else if (tabName === "aircraft") {
      await searchRegistration(state.currentReg);
    } else if (tabName === "collect") {
      await loadWatchlist();
      await refreshStatsPill();
    } else if (tabName === "ai") {
      await loadSettingsAndMeta();
    }
    setTimeout(() => window.AeroCharts.resizeAll(), 40);
  }

  // ==================== Global Stats & Settings ====================
  function updateStatsUI(stats) {
    const pill = document.getElementById("dbStatusText");
    if (pill && stats) {
      pill.textContent = `总计 ${stats.total_records} 条 (真实 ${stats.real_records} · 示例 ${stats.demo_records}) · ${stats.db_size_kb} KB`;
    }
    const grid = document.getElementById("dbStatsGrid");
    if (grid && stats) {
      grid.innerHTML = `
        <div class="mini-stat"><div class="kpi-label">总执飞记录</div><div class="kpi-value mono">${stats.total_records}</div></div>
        <div class="mini-stat"><div class="kpi-label">真实采集/导入</div><div class="kpi-value mono" style="color:var(--emerald)">${stats.real_records}</div></div>
        <div class="mini-stat"><div class="kpi-label">示例演示记录</div><div class="kpi-value mono" style="color:var(--purple)">${stats.demo_records}</div></div>
        <div class="mini-stat"><div class="kpi-label">覆盖航班数</div><div class="kpi-value mono">${stats.unique_flights}</div></div>
        <div class="mini-stat"><div class="kpi-label">机队/彩绘档案</div><div class="kpi-value mono">${stats.fleet_aircraft} / ${stats.special_liveries}</div></div>
        <div class="mini-stat"><div class="kpi-label">数据库体积</div><div class="kpi-value mono">${stats.db_size_kb} KB</div></div>
      `;
    }
  }

  async function loadAuthStatus() {
    try {
      const st = await window.AeroAPI.getAuthStatus();
      const label = document.getElementById("authBtnLabel");
      const banner = document.getElementById("authModeBanner");
      const loggedPane = document.getElementById("authLoggedInPane");
      const formPane = document.getElementById("authFormPane");
      if (banner) {
        banner.innerHTML =
          st.mode === "cloud"
            ? `☁️ <strong>Cloudflare 云端账号模式已启用</strong>：手机与电脑登录同一账号，自动加密共享 DeepSeek / 千问 / Gemini API Key。`
            : `💻 <strong>当前为本机预览模式</strong>：可立即体验注册/登录与 8–15 位密码校验；按 <code>cloud_auth_worker/README_DEPLOY.md</code> 部署免费 Cloudflare Worker 后，自动升级为手机+电脑跨端共享！`;
      }
      if (st.logged_in && st.user) {
        if (label) label.textContent = st.user.username;
        document.getElementById("authCurrentUsername").textContent = st.user.username;
        loggedPane.classList.remove("hidden");
        formPane.classList.add("hidden");
      } else {
        if (label) label.textContent = "登录 / 注册";
        loggedPane.classList.add("hidden");
        formPane.classList.remove("hidden");
      }
    } catch {
      // ignore
    }
  }

  async function refreshStatsPill() {
    try {
      const stats = await window.AeroAPI.getStats();
      updateStatsUI(stats);
    } catch {
      // ignore
    }
  }

  async function loadSettingsAndMeta() {
    try {
      const data = await window.AeroAPI.getSettings();
      AeroLibrary.setModels(data.aircraft_ref);
      updateStatsUI(data.stats);

      // Fill airport datalist
      const dl = document.getElementById("airportDatalist");
      if (dl && data.airports) {
        dl.innerHTML = data.airports
          .map((a) => `<option value="${esc(a.iata)}">${esc(a.name)} (${esc(a.city)})</option>`)
          .join("");
      }

      // Fill AI settings form
      const ai = data.settings.ai;
      document.getElementById("setActiveProvider").value = ai.active_provider || "deepseek";
      document.getElementById("setEnableFallback").checked = Boolean(ai.enable_fallback);
      ["deepseek", "qwen", "gemini"].forEach((pid) => {
        const p = ai.providers[pid] || {};
        const keyEl = document.getElementById(`key-${pid}`);
        const modEl = document.getElementById(`model-${pid}`);
        const urlEl = document.getElementById(`url-${pid}`);
        const stEl = document.getElementById(`status-${pid}`);
        if (keyEl) {
          keyEl.value = "";
          keyEl.placeholder = p.has_key
            ? `已保存 (${p.api_key_masked}) — 留空保持不变，输入新 Key 覆盖`
            : keyEl.placeholder;
        }
        if (modEl) modEl.value = p.model || "";
        if (urlEl) urlEl.value = p.base_url || "";
        if (stEl) {
          stEl.textContent = p.has_key ? "已配置 Key" : "未配置";
          stEl.className = `badge ${p.has_key ? "badge-real" : ""}`;
        }
      });

      const coll = data.settings.collector || {};
      document.getElementById("setInAppAutoCollect").checked = Boolean(coll.in_app_auto_collect);
      document.getElementById("setIntervalMin").value = coll.interval_minutes || 30;
      document.getElementById("setRetentionDays").value = coll.retention_days ?? 30;

      // Aviation data sources list
      const provList = document.getElementById("aviationProvidersList");
      if (provList && data.providers) {
        provList.innerHTML = data.providers
          .map(
            (p) => `
          <div class="provider-status-row">
            <div>
              <strong>${esc(p.name)}</strong>
              <div class="muted text-sm">${esc(p.note)}</div>
            </div>
            <span class="badge ${p.active ? "badge-real" : ""}">${p.active ? "已启用" : "未配置"} · ${esc(p.type)}</span>
          </div>`
          )
          .join("");
      }
    } catch (err) {
      showToast(`加载配置失败: ${err.message}`, "error");
    }
  }

  // ==================== TAB 1: FLIGHT PATTERN ====================
  async function loadPopularFlights() {
    try {
      const data = await window.AeroAPI.getPopularFlights(state.includeDemo);
      return data;
    } catch {
      return { flights: [] };
    }
  }

  let queryVersion = 0;
  async function searchFlight(rawFlightNo, record = false, leg = null) {
    const fn = (rawFlightNo || "").trim().toUpperCase();
    if (!fn) return showToast("请输入航班号", "error");
    if (record) AeroLibrary.remember(fn);
    const version = ++queryVersion;
    if (!leg && !record && fn === state.currentFlight) leg = state.currentLeg;
    state.currentLeg = leg;
    state.currentFlight = fn;
    document.getElementById("flightInput").value = fn;
    document.getElementById("flightLiveProbeBox").classList.add("hidden");
    const days = Number(document.getElementById("flightDays").value || 60);

    const container = document.getElementById("flightResultContainer");
    const alertsArea = document.createElement("div");
    alertsArea.className = "alerts-stack";
    container.innerHTML = `<div class="card empty-state">正在统计 ${esc(fn)} 近 ${days} 天执飞规律...</div>`;
    alertsArea.innerHTML = "";

    try {
      const d = await withAircraftNames(window.AeroAPI.getFlightPattern(fn, days, state.includeDemo, leg));
      if (version !== queryVersion) return;
      const arrivals = !d.found && AeroView.movements(d.awaiting_aircraft, days, leg);
      const takeoffs = !d.found && AeroView.departures(d.board_departures, leg);
      const cancelled = !d.found && AeroView.cancellations(d.board_cancellations, leg);
      if (!d.found && d.legs?.length && !arrivals.length && !takeoffs.length && !cancelled.length) {
        showToast("所选航段在当前窗口无记录，已切换到有记录的航段", "info");
        return searchFlight(fn, false, AeroView.leg(d.legs[0]));
      }
      if (!d.found) {
        if (arrivals.length || takeoffs.length || cancelled.length) {
          state.currentLeg = leg;
          return AeroView.arrivalsOnly(container, d.flight_no, arrivals, d.airline?.name_zh, d.airline?.icao, d.cz_context, takeoffs, cancelled);
        }
        container.innerHTML = `
          <div class="card empty-state">
            <h3>暂无 ${esc(d.flight_no)} 的本地执飞记录</h3>
            <p>${esc(d.message)}</p>
            <div class="btn-group" style="justify-content:center; margin-top:12px;">
              <button class="btn btn-secondary" id="emptyProbeBtn" type="button"><ap-icon name="radar"></ap-icon> 实时雷达探测此刻动态</button>
              <button class="btn btn-primary" id="emptyGoImportBtn" type="button"><ap-icon name="box"></ap-icon> 去导入该航班历史</button>
            </div>
          </div>`;
        document.getElementById("emptyProbeBtn")?.addEventListener("click", probeCurrentFlightLive);
        document.getElementById("emptyGoImportBtn")?.addEventListener("click", () => {
          document.getElementById("impDefaultFlight").value = d.flight_no;
          switchTab("collect");
        });
        return;
      }

      state.currentLeg = {origin:d.origin.iata, destination:d.destination.iata};
      // Render alerts
      const alertsHtml = [];
      if (d.change_point?.detected) {
        alertsHtml.push(
          `<div class="alert-box ${d.change_point.severity === "high" ? "danger" : "warn"}">${esc(d.change_point.message)}</div>`
        );
      }
      if (d.special_liveries?.length) {
        const regLinks = d.special_liveries
          .map(
            (lv) =>
              `<button class="link-btn mono" data-jump-reg="${esc(lv.registration)}">${esc(lv.registration)}</button> (${esc(lv.livery_name)}, ${lv.count}次)`
          )
          .join(" · ");
        alertsHtml.push(`<div class="alert-box livery"><ap-icon name="paint"></ap-icon> <strong>彩绘/明星机出没记录：</strong>${regLinks}</div>`);
      }
      if (d.season_notice) {
        alertsHtml.push(`<div class="alert-box"><ap-icon name="calendar"></ap-icon> ${esc(d.season_notice)}</div>`);
      }
      alertsArea.innerHTML = alertsHtml.join("");

      // Render main flight dashboard
      const swapText = d.swap_rate === null ? "无计划对比" : `${d.swap_rate}%`;
      container.innerHTML = `
        <section class="card av-hero">
          <div class="flight-summary"><div class="av-flight"></div><aside class="today-plane"></aside></div>
        </section>
        <div id="legAlerts"></div>
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">主力执飞机型</div>
            <div class="kpi-value mono" style="color:var(--accent)">${esc(AeroLibrary.model(d.dominant_aircraft))}</div>
            <div class="kpi-sub">${esc(d.dominant_aircraft)} · <strong>${d.dominant_ratio == null ? "待核" : "占比 "+d.dominant_ratio+"%"}</strong></div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">宽体机执飞率</div>
            <div class="kpi-value mono" style="color:${d.widebody_rate >= 70 ? "var(--emerald)" : d.widebody_rate >= 30 ? "var(--gold)" : "var(--text-main)"}">${d.widebody_rate == null ? "—" : d.widebody_rate+"%"}</div>
            <div class="progress-track"><div class="progress-fill" style="width:${d.widebody_rate ?? 0}%"></div></div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">执飞稳定度评分</div>
            <div class="kpi-value mono">${d.stability_score ?? "—"} <span class="text-sm muted">/ 100</span></div>
            <div class="kpi-sub">${d.stability_grade ? esc(d.stability_grade)+" 级 · " : ""}${esc(d.stability_label)}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">计划/实际换机率</div>
            <div class="kpi-value mono" style="color:${(d.swap_rate || 0) >= 20 ? "var(--rose)" : "var(--emerald)"}">${swapText}</div>
            <div class="kpi-sub">连续 <strong>${d.current_streak.days} 条记录</strong> ${esc(AeroLibrary.model(d.current_streak.aircraft))}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">统计样本与机龄</div>
            <div class="kpi-value mono">${d.total_flights} <span class="text-sm muted">班</span></div>
            <div class="kpi-sub">平均机龄 ${d.avg_age !== null ? d.avg_age + " 年" : "未知"} · 机号 ${d.registrations.length} 架</div>
          </div>
        </div>

        <div class="charts-grid-2">
          <div class="card">
            <div class="card-header">
              <h3><ap-icon name="calendar"></ap-icon> 星期执飞周期热力图（近 ${d.days} 天内各「星期几」累计次数）</h3>
            </div>
            <div id="chartWeekdayHeatmap" class="chart-box"></div>
            <div class="info-callout mt-8">${esc(d.weekday_summary)}</div>
          </div>
          <div class="card">
            <div class="card-header">
              <h3><ap-icon name="ring"></ap-icon> 执飞机型占比分布</h3>
            </div>
            <div id="chartAircraftDonut" class="chart-box"></div>
          </div>
        </div>

        <div class="card" style="margin-bottom:16px;">
          <div class="card-header">
            <h3><ap-icon name="chart"></ap-icon> 每日执飞时间线（柱高仅区分宽体/窄体 · 红框=换机日）</h3>
            <span class="muted text-sm">高柱 = 宽体客机 · 低柱 = 窄体/支线客机</span>
          </div>
          <div id="chartFlightTimeline" class="chart-box-tall"></div>
        </div>

        <!-- Local Rule Verdict + One-Click AI Report -->
        <div class="card ai-report-card">
          <div class="card-header">
            <div>
              <h3><ap-icon name="dots"></ap-icon> 规律研判与 AI 深度报告</h3>
              <p class="muted text-sm">下方为本地零消耗规则结论；点击右侧按钮可调用 DeepSeek / 千问 / Gemini 生成深度选座与趋势研判。</p>
            </div>
            <div class="btn-group">
              <select id="flightAiProvider" class="select-sm">
                <option value="">默认主力模型</option>
                <option value="deepseek">DeepSeek</option>
                <option value="qwen">通义千问</option>
                <option value="gemini">Gemini</option>
              </select>
              <button class="btn btn-accent" id="btnGenFlightAi" type="button"><ap-icon name="dots"></ap-icon> 生成 AI 深度研判报告</button>
            </div>
          </div>
          <div class="verdict-box">${esc(d.rule_based_verdict)}</div>
          <div id="flightAiReportOutput" class="markdown-body mt-12 hidden"></div>
        </div>

        <!-- Operating Registrations & Cabin Config -->
        <div class="card" style="margin-bottom:16px;">
          <div class="card-header">
            <h3><ap-icon name="plane"></ap-icon> 执飞机号轮换与客舱硬件档案（点击机号追踪完整轨迹）</h3>
            <span class="muted text-sm">共出现 ${d.registrations.length} 架不同注册号</span>
          </div>
          <div class="reg-cards-grid">
            ${
              d.registrations.length
                ? d.registrations
                    .map(
                      (r) => `
              <div class="reg-card ${r.is_special_livery ? "special" : ""}" data-jump-reg="${esc(r.registration)}">
                <div class="reg-card-top">
                  <strong class="mono" style="font-size:1.02rem;color:var(--accent)">${esc(r.registration)}</strong>
                  <span class="badge">${esc(AeroLibrary.model(r.aircraft_code))} · ${r.count}次 (${r.percentage}%)</span>
                </div>
                ${r.is_special_livery ? `<div class="mt-6"><span class="badge badge-gold"><ap-icon name="paint"></ap-icon> ${esc(r.livery_name)}</span></div>` : ""}
                <div class="text-sm muted mt-6">${esc(r.cabin_layout || "客舱构型待补充")}</div>
                <div class="text-sm muted mt-6">
                  ${r.has_wifi ? "📶 有 Wi-Fi" : "无 Wi-Fi 信息"} · 机龄 ${r.age_years !== null ? r.age_years + "年" : "未知"} · 最近 ${esc(r.last_seen)}
                </div>
              </div>`
                    )
                    .join("")
                : `<div class="muted text-sm">暂无注册号明细</div>`
            }
          </div>
        </div>

        <!-- Detailed History Table -->
        <div class="card">
          <div class="card-header">
            <h3><ap-icon name="box"></ap-icon> 近期执飞明细台账</h3>
            <span class="muted text-sm">展示最近 ${d.records.length} 条记录</span>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>日期</th>
                  <th>星期</th>
                  <th>航线</th>
                  <th>计划机型</th>
                  <th>实际执飞</th>
                  <th>机号</th>
                  <th>彩绘 / 客舱亮点</th>
                  <th>数据来源</th>
                </tr>
              </thead>
              <tbody>
                ${d.records
                  .map((r) => {
                    const swapped = r.scheduled_aircraft && r.scheduled_aircraft !== "UNKNOWN" && r.actual_aircraft !== "UNKNOWN" && r.scheduled_aircraft !== r.actual_aircraft;
                    return `
                  <tr>
                    <td class="mono">${esc(r.flight_date)}</td>
                    <td>${weekdayFromIso(r.flight_date)}</td>
                    <td class="mono">${esc(r.origin || "-")} → ${esc(r.destination || "-")}</td>
                    <td class="mono muted">${esc(r.scheduled_aircraft ? AeroLibrary.model(r.scheduled_aircraft) : "-")}</td>
                    <td>
                      <span class="mono" style="font-weight:700">${esc(AeroLibrary.model(r.actual_aircraft, r.registration, r.flight_date))}</span>
                      <span class="badge ${r.is_widebody ? "badge-wide" : "badge-narrow"}">${r.actual_aircraft === "UNKNOWN" ? "待核" : r.is_widebody ? "宽体" : "窄体"}</span>
                      ${swapped ? `<span class="badge badge-danger">换机</span>` : ""}
                    </td>
                    <td>
                      ${
                        r.registration
                          ? `<button class="link-btn mono" data-jump-reg="${esc(r.registration)}">${esc(r.registration)}</button>`
                          : `<span class="muted">${r.source === "trip_history" ? "机号待补充" : "-"}</span>`
                      }
                    </td>
                    <td class="text-sm">
                      ${r.is_special_livery ? `<span class="badge badge-gold"><ap-icon name="paint"></ap-icon> ${esc(r.livery_name)}</span>` : esc(r.cabin_layout || "-")}
                    </td>
                    <td>${sourceBadge(r.source, r.flight_no || d.flight_no)}</td>
                  </tr>`;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;

      container.querySelector("#legAlerts").append(alertsArea);
      AeroView.mount(container, {
        resetCalendar:record, fn:d.flight_no, iata:d.airline.iata, icao:d.airline.icao, name:d.airline.name_zh,
        legs:d.legs, origin:d.origin.iata, destination:d.destination.iata, from:d.origin.name_zh, to:d.destination.name_zh,
        rows:d.records, days, awaiting:d.awaiting_aircraft, czContext:d.cz_context,
        landingTimes:d.landing_times, departures:d.board_departures, cancellations:d.board_cancellations,
        sample:d.sample_days, model:AeroLibrary.model(d.dominant_aircraft),
        ratio:d.dominant_ratio, wb:d.widebody_rate,
        source:d.demo_flights ? "真实 "+d.real_flights+" / 示例 "+d.demo_flights : "采集记录 · "+d.total_flights+" 条"
      }, selected => searchFlight(fn, false, selected));
      // Bind clicks inside rendered flight dashboard
      container.querySelectorAll("[data-jump-reg]").forEach((el) => {
        el.addEventListener("click", () => jumpToRegistration(el.dataset.jumpReg));
      });
      document.getElementById("btnGenFlightAi")?.addEventListener("click", async () => {
        const btn = document.getElementById("btnGenFlightAi");
        const out = document.getElementById("flightAiReportOutput");
        const prov = document.getElementById("flightAiProvider").value || null;
        btn.disabled = true;
        btn.textContent = "⏳ AI 正在研判规律...";
        out.classList.remove("hidden");
        out.innerHTML = `<div class="muted">正在调用大模型分析 ${esc(d.flight_no)} 的确定性统计指标...</div>`;
        try {
          const res = await window.AeroAPI.analyzeFlightAI({
            flight_no: d.flight_no, origin:d.origin.iata, destination:d.destination.iata,
            days,
            include_demo: state.includeDemo,
            provider: prov,
          });
          if (!res.ok) {
            out.innerHTML = `<div class="alert-box warn">${esc(res.error)}</div>`;
          } else {
            out.innerHTML = `
              <div class="muted text-sm mb-8">由 <strong>${esc(res.provider_label)}</strong> (${esc(res.model)}) 生成 · 耗时 ${res.latency_ms} ms</div>
              ${renderMarkdown(res.content)}`;
          }
        } catch (err) {
          out.innerHTML = `<div class="alert-box danger">${esc(err.message)}</div>`;
        } finally {
          btn.disabled = false;
          btn.innerHTML = "<ap-icon name='dots'></ap-icon> 生成 AI 深度研判报告";
        }
      });

      // Render ECharts
      window.AeroCharts.renderWeekdayHeatmap("chartWeekdayHeatmap", d);
      window.AeroCharts.renderAircraftDonut("chartAircraftDonut", d);
      window.AeroCharts.renderFlightTimeline("chartFlightTimeline", d);
    } catch (err) {
      if (version !== queryVersion) return;
      container.innerHTML = `<div class="card alert-box danger">查询出错：${esc(err.message)}</div>`;
    }
  }

  async function probeCurrentFlightLive() {
    const fn = document.getElementById("flightInput").value.trim().toUpperCase();
    if (!fn) return showToast("请输入航班号", "error");
    const box = document.getElementById("flightLiveProbeBox");
    box.classList.remove("hidden");
    box.innerHTML = `📡 正在向免费 ADS-B 雷达 (adsb.lol + adsbdb) 探测 <strong>${esc(fn)}</strong> 的实时状态...`;
    try {
      const res = await window.AeroAPI.probeFlightLive(fn);
      const routeStr = res.route
        ? `航线字典识别：<strong>${esc(res.route.origin)} → ${esc(res.route.destination)}</strong> (${esc(res.route.airline_name)})`
        : "未命中公开呼号航线字典";
      if (res.is_airborne && res.live) {
        box.innerHTML = `
          <div>
            🟢 <strong>实时在飞捕获！</strong> 呼号 <span class="mono">${esc(res.live.callsign)}</span> ·
            执飞机型 <strong>${esc(res.live.aircraft_icao)}</strong> ·
            机号 <strong class="mono">${esc(res.live.registration || "未知")}</strong> ·
            高度 ${esc(res.live.alt_baro ?? "-")} ft · 地速 ${esc(res.live.ground_speed ?? "-")} kt
          </div>
          <div class="muted text-sm mt-6">${routeStr} · 已自动写入本地真实历史库 (${esc(res.saved_status)})</div>`;
        showToast(`实时雷达捕获 ${fn}，已自动存入本地库！`, "success");
        await refreshStatsPill();
        await searchFlight(fn);
      } else {
        box.innerHTML = `
          <div>🟡 <strong>${esc(res.flight_no)}</strong>（雷达呼号 <span class="mono">${esc(res.callsign)}</span>）此刻未在免费 ADS-B 雷达中捕获到在飞信号（可能当前未起飞/已落地，或暂处地面站盲区）。</div>
          <div class="muted text-sm mt-6">${routeStr} · 提示：可点击「⭐ 每日蹲守」让定时任务在白天起飞时段自动捕获！</div>`;
      }
    } catch (err) {
      box.innerHTML = `<span style="color:var(--rose)">实时探测失败：${esc(err.message)}</span>`;
    }
  }

  // ==================== TAB 2: ROUTE COMPARISON ====================
  async function loadPopularRoutes() {
    try {
      const data = await window.AeroAPI.getPopularRoutes(state.includeDemo);
      const wrap = document.getElementById("popularRoutePills");
      if (!data.routes.length) {
        wrap.innerHTML = `<span class="muted text-sm">暂无航线记录</span>`;
        return;
      }
      wrap.innerHTML = data.routes
        .slice(0, 10)
        .map(
          (r) => `
        <button class="pill-btn" data-rt-o="${esc(r.origin)}" data-rt-d="${esc(r.destination)}" type="button">
          <span class="mono">${esc(r.origin)}→${esc(r.destination)}</span>
          <span class="muted">${esc(r.origin_name.slice(0, 2))}-${esc(r.destination_name.slice(0, 2))} (${r.flight_count}班)</span>
        </button>`
        )
        .join("");
      wrap.querySelectorAll("[data-rt-o]").forEach((btn) => {
        btn.addEventListener("click", () => {
          document.getElementById("routeOrigin").value = btn.dataset.rtO;
          document.getElementById("routeDest").value = btn.dataset.rtD;
          runRouteCompare();
        });
      });
    } catch {
      // ignore
    }
  }

  async function runRouteCompare() {
    const ori = document.getElementById("routeOrigin").value.trim().toUpperCase();
    const dst = document.getElementById("routeDest").value.trim().toUpperCase();
    if (ori.length !== 3 || dst.length !== 3) {
      return showToast("请输入 3 位机场三字码（如 SHA 和 PEK）", "error");
    }
    const days = Number(document.getElementById("routeDays").value || 60);
    const bidir = document.getElementById("routeBidir").checked;
    const sameCity = document.getElementById("routeSameCity")?.checked ?? true;
    const container = document.getElementById("routeResultContainer");
    document.getElementById("routeAiBox").classList.add("hidden");
    container.innerHTML = `<div class="card empty-state">正在对比 ${esc(ori)} → ${esc(dst)} 航线各航班宽体率...</div>`;

    try {
      const d = await withAircraftNames(window.AeroAPI.compareRoute(ori, dst, days, bidir, state.includeDemo, sameCity));
      const pending = AeroView.routeMovements(d.awaiting_aircraft, days, () => true);
      function showArrivals() {
        AeroView.routeArrivals(container, pending, !d.flight_count, (fn, leg) => {
          document.getElementById("flightDays").value = String(days);
          switchTab("flight");
          searchFlight(fn, true, leg);
        }, {}, d.cz_context);
      }
      if (!d.flight_count && pending.length) {
        container.replaceChildren();
        return showArrivals();
      }
      if (!d.flight_count) {
        container.innerHTML = `<div class="card empty-state">近 ${days} 天本地库暂无 ${esc(ori)} → ${esc(dst)} 的航班记录。试试上方热门航线，或导入该航线历史数据。</div>`;
        return;
      }

      container.innerHTML = `
        <div class="award-grid">
          <div class="card">
            <div class="kpi-label"><ap-icon name="cup"></ap-icon> 宽体率较高的候选航班</div>
            ${
              d.best_widebody
                ? `<div class="kpi-value mono" style="color:var(--emerald)">${esc(d.best_widebody.flight_no)}</div>
                   <div class="kpi-sub">${esc(d.best_widebody.airline.name_zh)} · 主力 ${esc(AeroLibrary.model(d.best_widebody.dominant_aircraft))} · 宽体率 <strong>${d.best_widebody.widebody_rate}%</strong> · 稳定 ${d.best_widebody.stability_score}分</div>`
                : `<div class="kpi-sub mt-8">暂无满足样本要求的高宽体率航班</div>`
            }
          </div>
          <div class="card">
            <div class="kpi-label"><ap-icon name="chart"></ap-icon> 已记录机型最稳定</div>
            ${
              d.most_stable
                ? `<div class="kpi-value mono" style="color:var(--accent)">${esc(d.most_stable.flight_no)}</div>
                   <div class="kpi-sub">主力 ${esc(AeroLibrary.model(d.most_stable.dominant_aircraft))} · ${esc(d.most_stable.stability_grade)} 级 (${d.most_stable.stability_score}分)</div>`
                : '<div class="kpi-sub mt-8">有效日期不足 7 天，暂不评级</div>'
            }
          </div>
          <div class="card">
            <div class="kpi-label"><ap-icon name="alert"></ap-icon> 需重点留意换机波动</div>
            ${
              d.highest_risk
                ? `<div class="kpi-value mono" style="color:var(--gold)">${esc(d.highest_risk.flight_no)}</div>
                   <div class="kpi-sub">换机率 ${d.highest_risk.swap_rate}% · 稳定 ${d.highest_risk.stability_score}分 ${d.highest_risk.has_change_point ? "· 近期有换型拐点" : ""}</div>`
                : '<div class="kpi-sub mt-8">暂无符合条件的换机记录</div>'
            }
          </div>
        </div>

        <div class="card" style="margin-bottom:16px;">
          <div class="card-header">
            <h3><ap-icon name="chart"></ap-icon> ${esc(d.origin.name_zh)}(${esc(d.origin.iata)}) ${d.bidirectional ? "⇄" : "→"} ${esc(d.destination.name_zh)}(${esc(d.destination.iata)}) 宽体率与稳定度排行</h3>
          </div>
          <div id="chartRouteCompare" class="chart-box"></div>
        </div>

        <div class="card">
          <div class="card-header">
            <h3><ap-icon name="box"></ap-icon> 航线航班综合排行榜（点击航班号查看深度规律）</h3>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>推荐分</th>
                  <th>航班号</th>
                  <th>航司</th>
                  <th>方向 / 时刻</th>
                  <th>主力机型</th>
                  <th>宽体率</th>
                  <th>换机率</th>
                  <th>稳定度</th>
                  <th>彩绘 / 预警</th>
                </tr>
              </thead>
              <tbody>
                ${d.flights
                  .map(
                    (f) => `
                  <tr>
                    <td class="mono" style="font-weight:800;color:var(--accent)">${f.recommend_score ?? "—"}</td>
                    <td><button class="link-btn mono" data-origin="${esc(f.origin)}" data-dest="${esc(f.destination)}" data-jump-flight="${esc(f.flight_no)}">${esc(f.flight_no)}</button></td>
                    <td>${esc(f.airline.name_zh)}</td>
                    <td class="mono">${esc(f.origin)}→${esc(f.destination)} <span class="muted">${esc(f.dep_time_sched)}</span></td>
                    <td><strong class="mono">${esc(AeroLibrary.model(f.dominant_aircraft))}</strong> <span class="muted">${f.dominant_ratio == null ? "待核" : "("+f.dominant_ratio+"%)"}</span></td>
                    <td class="mono" style="color:${f.widebody_rate >= 70 ? "var(--emerald)" : "var(--text-main)"}"><strong>${f.widebody_rate == null ? "—" : f.widebody_rate+"%"}</strong></td>
                    <td class="mono">${f.swap_rate === null ? "-" : f.swap_rate + "%"}</td>
                    <td>${gradeBadge(f.stability_grade, f.stability_score == null ? "样本不足" : f.stability_score + "分")}</td>
                    <td>
                      ${f.special_liveries.length ? `<span class="badge badge-gold"><ap-icon name="paint"></ap-icon> ${esc(f.special_liveries[0])}</span>` : ""}
                      ${f.has_change_point ? `<span class="badge badge-danger">近期换型</span>` : ""}
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;

      container.querySelectorAll("[data-jump-flight]").forEach((btn) => {
        btn.addEventListener("click", () => {
          switchTab("flight");
          searchFlight(btn.dataset.jumpFlight, true, btn.hasAttribute("data-origin") ? {origin:btn.dataset.origin, destination:btn.dataset.dest} : null);
        });
      });

      showArrivals();
      const decorate = AeroLibrary.addFlightLogos(container, d.flights);
      window.AeroCharts.renderRouteComparison("chartRouteCompare", d, decorate);
    } catch (err) {
      container.innerHTML = `<div class="card alert-box danger">${esc(err.message)}</div>`;
    }
  }

  async function runRouteAI() {
    const ori = document.getElementById("routeOrigin").value.trim().toUpperCase();
    const dst = document.getElementById("routeDest").value.trim().toUpperCase();
    const days = Number(document.getElementById("routeDays").value || 60);
    const bidir = document.getElementById("routeBidir").checked;
    const box = document.getElementById("routeAiBox");
    box.classList.remove("hidden");
    box.innerHTML = `<div class="muted"><ap-icon name="dots"></ap-icon> 正在调用 AI 综合对比 ${esc(ori)} → ${esc(dst)} 各航班宽体与客舱体验...</div>`;
    try {
      const res = await window.AeroAPI.analyzeRouteAI({
        origin: ori,
        destination: dst,
        days,
        bidirectional: bidir,
        same_city: document.getElementById("routeSameCity")?.checked ?? true,
        include_demo: state.includeDemo,
      });
      if (!res.ok) {
        box.innerHTML = `<div class="alert-box warn">${esc(res.error)}</div>`;
      } else {
        box.innerHTML = `
          <div class="card-header">
            <h3><ap-icon name="dots"></ap-icon> AI 航线选班推荐</h3>
            <span class="muted text-sm">${esc(res.provider_label)} (${esc(res.model)}) · ${res.latency_ms} ms</span>
          </div>
          <div class="markdown-body">${renderMarkdown(res.content)}</div>`;
      }
    } catch (err) {
      box.innerHTML = `<div class="alert-box danger">${esc(err.message)}</div>`;
    }
  }

  // ==================== TAB 3: AIRCRAFT & LIVERIES ====================
  function jumpToRegistration(reg) {
    state.currentReg = reg;
    document.getElementById("regInput").value = reg;
    switchTab("aircraft");
  }

  async function loadSpecialLiveries() {
    try {
      const data = await window.AeroAPI.getLiveries();
      const gallery = document.getElementById("liveryGallery");
      gallery.innerHTML = data.liveries
        .map(
          (lv) => `
        <div class="reg-card special" data-livery-reg="${esc(lv.registration)}">
          <div class="reg-card-top">
            <strong class="mono" style="font-size:1.05rem;color:var(--accent)">${esc(lv.registration)}</strong>
            <span class="badge badge-info">${esc(lv.aircraft_icao)}</span>
          </div>
          <div class="mt-6"><span class="badge badge-gold"><ap-icon name="paint"></ap-icon> ${esc(lv.livery_name)}</span></div>
          <div class="text-sm mt-6"><strong>${esc(lv.airline_name)}</strong> · ${esc(lv.aircraft_name)}</div>
          <div class="text-sm muted mt-6">${esc(lv.cabin_layout || lv.notes || "")}</div>
          <div class="text-sm muted mt-6">本地记录 ${lv.record_count} 班 ${lv.last_flight_date ? "· 最近 " + esc(lv.last_flight_date) : ""}</div>
        </div>`
        )
        .join("");
      gallery.querySelectorAll("[data-livery-reg]").forEach((card) => {
        card.addEventListener("click", () => {
          searchRegistration(card.dataset.liveryReg);
          window.scrollTo({ top: 0, behavior: "smooth" });
        });
      });
    } catch {
      // ignore
    }
  }

  async function searchRegistration(rawReg) {
    const reg = AeroLibrary.registration(rawReg);
    if (!reg) return showToast("请输入飞机注册号", "error");
    state.currentReg = reg;
    document.getElementById("regInput").value = reg;
    document.getElementById("regLiveProbeBox").classList.add("hidden");
    const container = document.getElementById("regResultContainer");
    container.innerHTML = `<div class="card empty-state">正在查询 ${esc(reg)} 档案与历史记录...</div>`;

    try {
      const d = await withAircraftNames(window.AeroAPI.getAircraftHistory(reg, 90, state.includeDemo));
      if (state.currentReg !== reg) return;
      const fl = d.fleet;
      const label = fl && AeroLibrary.variant(fl.aircraft_icao, d.registration, d.records[0]?.flight_date);
      container.innerHTML = `
        <div class="card">
          <div class="reg-identity">
          <div class="flight-hero">
            <div class="route-display">
              <span class="flight-code-big mono">${esc(d.registration)}</span>
              ${fl ? `<span class="badge badge-info">${esc(fl.aircraft_icao)} · ${esc(label || fl.aircraft_name)}</span>` : ""}
              ${fl?.is_special_livery ? `<span class="badge badge-gold"><ap-icon name="paint"></ap-icon> ${esc(fl.livery_name)}</span>` : ""}
            </div>
            <div class="muted text-sm mono">
              ${fl?.icao_hex ? `Mode-S Hex: ${esc(fl.icao_hex)}` : "提示：点击上方「实时雷达定位」可从免费 adsbdb 自动补全机号档案"}
            </div>
          </div>
          </div>

          ${
            fl
              ? `<div class="info-callout">
                  <strong>${esc(fl.airline_name || "未知航司")}</strong> ·
                  客舱布局：${esc(fl.cabin_layout || "待补充")} ·
                  机龄：${fl.age_years !== null ? fl.age_years + " 年" : "未知"} ·
                  ${fl.has_wifi ? "📶 配备机上 Wi-Fi" : "Wi-Fi 信息待确认"}
                  ${fl.notes ? `<div class="mt-6 muted">${esc(fl.notes)}</div>` : ""}
                 </div>`
              : `<div class="info-callout">本地机队字典暂未收录 ${esc(d.registration)}，点击「📡 实时雷达定位」可立即联网从免费 adsbdb 抓取全球飞机档案并查看此刻是否在飞！</div>`
          }

          <div class="two-col-grid mt-16">
            <div>
              <h4 class="section-subtitle">常飞航线 TOP</h4>
              <div class="providers-status-list mt-8">
                ${
                  d.top_routes.length
                    ? d.top_routes
                        .map(
                          (rt) => `
                    <div class="provider-status-row">
                      <strong class="mono">${esc(rt.route)}</strong>
                      <span>${rt.count} 班 (${rt.percentage}%)</span>
                    </div>`
                        )
                        .join("")
                    : `<div class="muted text-sm">暂无本地航线统计</div>`
                }
              </div>
            </div>
            <div>
              <h4 class="section-subtitle">常执飞航班号 TOP</h4>
              <div class="providers-status-list mt-8">
                ${
                  d.top_flights.length
                    ? d.top_flights
                        .map(
                          (fn) => `
                    <div class="provider-status-row">
                      <button class="link-btn mono" data-jump-flight="${esc(fn.flight_no)}">${esc(fn.flight_no)}</button>
                      <span>${fn.count} 班 (${fn.percentage}%)</span>
                    </div>`
                        )
                        .join("")
                    : `<div class="muted text-sm">暂无本地航班记录</div>`
                }
              </div>
            </div>
          </div>

          ${
            d.records.length
              ? `<div class="table-wrap mt-16">
                  <table class="data-table">
                    <thead>
                      <tr><th>日期</th><th>航班号</th><th>航线</th><th>机型</th><th>来源</th></tr>
                    </thead>
                    <tbody>
                      ${d.records
                        .slice(0, 20)
                        .map(
                          (r) => `
                        <tr>
                          <td class="mono">${esc(r.flight_date)}</td>
                          <td><button class="link-btn mono" data-origin="${esc(r.origin)}" data-dest="${esc(r.destination)}" data-jump-flight="${esc(r.flight_no)}">${esc(r.flight_no)}</button></td>
                          <td class="mono">${esc(r.origin || "-")} → ${esc(r.destination || "-")}</td>
                          <td class="mono">${esc(AeroLibrary.model(r.actual_aircraft, d.registration, r.flight_date))}</td>
                          <td>${sourceBadge(r.source, r.flight_no)}</td>
                        </tr>`
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>`
              : ""
          }
        </div>
      `;

      if (fl || d.records.some(r => r.source !== "demo")) {
        AeroLibrary.mountPhoto(container.querySelector(".reg-identity"), d.registration, "", "registration",
          d.records[0]?.actual_aircraft || fl?.aircraft_icao);
      }
      AeroLibrary.addFlightLogos(container, d.records);
      container.querySelectorAll("[data-jump-flight]").forEach((btn) => {
        btn.addEventListener("click", () => {
          switchTab("flight");
          searchFlight(btn.dataset.jumpFlight, true, btn.hasAttribute("data-origin") ? {origin:btn.dataset.origin, destination:btn.dataset.dest} : null);
        });
      });
    } catch (err) {
      container.innerHTML = `<div class="card alert-box danger">${esc(err.message)}</div>`;
    }
  }

  async function probeCurrentRegLive() {
    const reg = document.getElementById("regInput").value.trim().toUpperCase();
    if (!reg) return showToast("请输入飞机注册号", "error");
    const box = document.getElementById("regLiveProbeBox");
    box.classList.remove("hidden");
    box.innerHTML = `📡 正在向免费 adsbdb + adsb.lol 探测 <strong>${esc(reg)}</strong> 的档案与实时空中坐标...`;
    try {
      const res = await window.AeroAPI.probeAircraftLive(reg);
      const meta = res.aircraft_meta;
      const metaLine = meta
        ? `全球机队字典命中：<strong>${esc(meta.aircraft_name)} (${esc(meta.aircraft_icao)})</strong> · 所属：${esc(meta.airline_name || meta.owner_raw)} · Hex <span class="mono">${esc(meta.icao_hex)}</span>`
        : "adsbdb 字典未返回该机号";
      if (res.is_airborne && res.live) {
        const rt = res.route ? `${res.route.origin} → ${res.route.destination}` : "航线待识别";
        box.innerHTML = `
          <div>
            🟢 <strong>此刻正在空中执飞！</strong> 呼号 <span class="mono">${esc(res.live.callsign || "-")}</span> ·
            航线 ${esc(rt)} · 高度 ${esc(res.live.alt_baro ?? "-")} ft · 地速 ${esc(res.live.ground_speed ?? "-")} kt
          </div>
          <div class="muted text-sm mt-6">${metaLine} · 已自动更新至本地数据库</div>`;
        showToast(`捕获到 ${reg} 正在空中飞行！`, "success");
      } else {
        box.innerHTML = `
          <div>🟡 <strong>${esc(res.registration)}</strong> 当前未在免费雷达中检测到在飞信号（可能正在地面停场/过夜或暂离接收站覆盖）。</div>
          <div class="muted text-sm mt-6">${metaLine}</div>`;
      }
      await searchRegistration(reg);
      await refreshStatsPill();
    } catch (err) {
      box.innerHTML = `<span style="color:var(--rose)">雷达定位失败：${esc(err.message)}</span>`;
    }
  }

  // ==================== TAB 4: WATCHLIST & IMPORTER ====================
  async function loadWatchlist() {
    try {
      const data = await window.AeroAPI.getWatchlist();
      const body = document.getElementById("watchlistBody");
      body.innerHTML = data.items.length
        ? data.items
            .map(
              (it) => `
          <tr>
            <td><input type="checkbox" data-watch-toggle="${it.id}" ${it.enabled ? "checked" : ""} /></td>
            <td><span class="badge ${it.watch_type === "registration" ? "badge-gold" : "badge-info"}">${it.watch_type === "registration" ? "机号" : "航班"}</span></td>
            <td class="mono" style="font-weight:700">${esc(it.target_value)}</td>
            <td class="text-sm">${esc(it.label || "-")} ${it.callsign_override ? `<span class="mono muted">(${esc(it.callsign_override)})</span>` : ""}</td>
            <td class="text-sm muted">${esc(it.last_result || "尚未抓拍")}</td>
            <td><button class="btn btn-ghost btn-xs" data-watch-del="${it.id}" type="button">删除</button></td>
          </tr>`
            )
            .join("")
        : `<tr><td colspan="6" class="muted" style="text-align:center;">关注清单为空，快添加你常飞的航班或心仪彩绘机吧！</td></tr>`;

      body.querySelectorAll("[data-watch-toggle]").forEach((cb) => {
        cb.addEventListener("change", async () => {
          await window.AeroAPI.updateWatchlist(cb.dataset.watchToggle, { enabled: cb.checked });
          showToast(cb.checked ? "已启用关注目标" : "已暂停关注目标", "info");
        });
      });
      body.querySelectorAll("[data-watch-del]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await window.AeroAPI.deleteWatchlist(btn.dataset.watchDel);
          showToast("已删除关注项", "info");
          await loadWatchlist();
          await refreshStatsPill();
        });
      });

      const csBanner = document.getElementById("cloudStatusBanner");
      if (csBanner && data.cloud_status) {
        const cs = data.cloud_status;
        const ls = cs.latest_status || {};
        const remoteTag = cs.has_git_remote
          ? `<span class="badge badge-real">已绑定 GitHub 远端</span>`
          : `<span class="badge badge-gold">待绑定 GitHub 仓库</span>`;
        const runInfo = ls.last_run_bjt
          ? `最近云端快照：${esc(ls.last_run_bjt.replace("T", " ").slice(0, 19))} · 当日累计 ${ls.today_total_flights || 0} 班 · 已存 ${cs.daily_files_count} 天`
          : `本地已有 ${cs.daily_files_count} 天云端快照文件`;
        const auto = cs.auto_sync;
        const autoInfo = auto?.checked
          ? `<div class="mt-6"><span class="badge ${auto.ok ? "badge-real" : "badge-gold"}">${auto.ok ? "自动同步成功" : "自动同步待重试"}</span> ${esc(auto.checked.slice(5, 16).replace("T", " "))} · ${esc(auto.summary)}</div>`
          : "";
        const kv = auto?.kv;
        const quota = kv ? `<div class="mt-6"><span class="badge ${kv.warning ? "badge-gold" : "badge-real"}">KV ${kv.warning ? "用量预警" : "今日用量"}</span> 读取 ${esc(String(kv.read))}/100000 · 写入 ${esc(String(kv.write))}/1000 · ${esc(kv.checked.slice(5,16).replace("T"," "))} 更新 · 北京时间 08:00 重置</div>` : "";
        const health = auto?.radar_health;
        const feeds = Object.entries(health?.sources || {}).map(([name, feed]) => {
          const label = name === "buffer" ? "补采缓存" : name;
          const text = feed.empty_runs >= 3 ? `连续 ${feed.empty_runs} 轮无匹配` : `本轮 ${feed.received}`;
          const stored = feed.stored_today == null ? "" : ` · 今日保留 ${feed.stored_today}`;
          return `<div class="mt-6"><span class="badge ${feed.empty_runs >= 3 ? "badge-gold" : "badge-real"}">${esc(label)}</span> ${esc(text + stored)}</div>`;
        }).join("");
        const alerts = (health?.alerts || []).map(msg => {
          if (msg.startsWith("Archive")) return "历史归档补采延迟";
          if (msg.startsWith("Projected")) return "预计缓存日读取量达到免费额度的 50%";
          if (msg.startsWith("Incomplete")) return "部分缓存请求失败";
          return "";
        }).filter(Boolean).map(msg => `<div class="mt-6">${esc(msg)}</div>`).join("");
        const details = feeds ? `<details class="mt-6"><summary>数据源健康 · 归档至 ${esc(health.archive_day || "未知")} · ${health.alerts?.length || 0} 项提醒</summary>${alerts}${feeds}</details>` : "";
        const overview = AeroLibrary.westernBrief(ls.western_today);
        const west = overview ? `<div class="mt-6">${esc(overview)}</div>` : "";
        csBanner.innerHTML = `${remoteTag} <span class="muted">${runInfo}</span>${autoInfo}${west}${quota}${details}`;
      }

      const logsEl = document.getElementById("collectLogsList");
      logsEl.innerHTML = data.logs.length
        ? data.logs
            .map(
              (lg) => `
          <div class="log-row">
            <span class="mono muted">${esc(lg.run_at.replace("T", " ").slice(0, 19))}</span>
            <span class="badge">${esc(lg.trigger_type)}</span>
            <span>${esc(lg.summary)}</span>
          </div>`
            )
            .join("")
        : `<div class="muted text-sm">暂无抓拍日志，点击上方「立即全量抓拍一次」试试！</div>`;
    } catch (err) {
      showToast(`加载关注清单失败: ${err.message}`, "error");
    }
  }

  async function handleAddWatch() {
    const watch_type = document.getElementById("watchType").value;
    const target_value = document.getElementById("watchTarget").value.trim();
    const callsign_override = document.getElementById("watchCallsign").value.trim();
    const label = document.getElementById("watchLabel").value.trim();
    if (!target_value) return showToast("请填写目标航班号或注册号", "error");
    try {
      await window.AeroAPI.addWatchlist({ watch_type, target_value, callsign_override, label });
      document.getElementById("watchTarget").value = "";
      document.getElementById("watchCallsign").value = "";
      document.getElementById("watchLabel").value = "";
      showToast("已添加到关注清单", "success");
      await loadWatchlist();
      await refreshStatsPill();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleSyncCloud(triggerBtnId) {
    const btn = document.getElementById(triggerBtnId);
    const origText = btn ? btn.textContent : "";
    const box = document.getElementById("collectSweepResult");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "☁️ 正在同步云端...";
    }
    try {
      const res = await window.AeroAPI.syncCloud(true);
      if (box) {
        box.classList.remove("hidden");
        box.innerHTML = `<strong>${esc(res.summary)}</strong>`;
      }
      if (!res.ok) {
        showToast(res.summary, "error", 7000);
        return;
      }
      showToast(res.summary, "success", 5000);
      updateStatsUI(res.stats);
      await loadWatchlist();
      const [fData] = await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      if (!state.currentFlight && fData?.flights?.[0]?.flight_no) {
        await searchFlight(fData.flights[0].flight_no);
      } else if (state.currentFlight && state.activeTab === "flight") {
        await searchFlight(state.currentFlight);
      }
    } catch (err) {
      showToast(`云端同步失败：${err.message}`, "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = origText;
      }
    }
  }

  async function handleRegionalSweep(triggerBtnId) {
    const btn = document.getElementById(triggerBtnId);
    const origText = btn ? btn.textContent : "";
    const box = document.getElementById("collectSweepResult");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "📡 正在全网扫频...";
    }
    if (box) {
      box.classList.remove("hidden");
      box.textContent = "正在扫描中国主要枢纽 + 亚太热门枢纽的免费实时 ADS-B 雷达并匹配航线...";
    }
    try {
      const res = await window.AeroAPI.sweepRegional();
      if (box) {
        const samples = (res.sample || [])
          .slice(0, 8)
          .map((s) => `${esc(s.flight_no)}(${esc(s.actual_aircraft)}${s.origin ? " " + esc(s.origin) + "→" + esc(s.destination) : ""})`)
          .join(" · ");
        box.innerHTML = `<div><strong>${esc(res.summary)}</strong></div>${samples ? `<div class="muted text-sm mt-6">本次捕获样本：${samples}</div>` : ""}`;
      }
      showToast(res.summary, "success", 5000);
      await loadWatchlist();
      await refreshStatsPill();
      const [fData] = await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      if (!state.currentFlight && fData?.flights?.[0]?.flight_no) {
        await searchFlight(fData.flights[0].flight_no);
      } else if (state.currentFlight && state.activeTab === "flight") {
        await searchFlight(state.currentFlight);
      }
    } catch (err) {
      if (box) box.textContent = `区域扫频失败：${err.message}`;
      showToast(`区域扫频失败：${err.message}`, "error");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = origText;
      }
    }
  }

  async function handleCollectNow() {
    const btn = document.getElementById("btnCollectNow");
    const box = document.getElementById("collectSweepResult");
    btn.disabled = true;
    btn.textContent = "📡 正在扫描免费雷达...";
    box.classList.remove("hidden");
    box.textContent = "正在并发探测关注清单中的所有目标...";
    try {
      const res = await window.AeroAPI.collectNow();
      box.innerHTML = `<strong>${esc(res.summary)}</strong>`;
      showToast(res.summary, res.hits_found > 0 ? "success" : "info");
      await loadWatchlist();
      await refreshStatsPill();
    } catch (err) {
      box.textContent = `抓拍失败：${err.message}`;
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "⚡ 立即全量抓拍一次";
    }
  }

  function showImportPreview(records, warnings, sourceLabel) {
    state.pendingImportRecords = records || [];
    state.pendingImportSource = sourceLabel;
    const area = document.getElementById("importPreviewArea");
    area.classList.remove("hidden");
    document.getElementById("importPreviewTitle").textContent = `解析预览：共识别 ${state.pendingImportRecords.length} 条记录`;
    document.getElementById("importWarnings").innerHTML = (warnings || [])
      .map((w) => `<div class="alert-box warn">${esc(w)}</div>`)
      .join("");
    document.getElementById("importPreviewBody").innerHTML = state.pendingImportRecords.length
      ? state.pendingImportRecords
          .map(
            (r) => `
        <tr>
          <td class="mono">${esc(r.flight_date)}</td>
          <td class="mono"><strong>${esc(r.flight_no)}</strong></td>
          <td class="mono">${esc(r.origin || "-")} → ${esc(r.destination || "-")}</td>
          <td class="mono">${esc(AeroLibrary.model(r.actual_aircraft, r.registration, r.flight_date))}</td>
          <td class="mono">${esc(r.registration || "-")}</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted" style="text-align:center;">未识别到可导入记录</td></tr>`;
    document.getElementById("btnCommitImport").disabled = state.pendingImportRecords.length === 0;
  }

  async function handleParseText() {
    const raw_text = document.getElementById("impRawText").value;
    try {
      const res = await window.AeroAPI.parseText({
        raw_text,
        default_flight_no: document.getElementById("impDefaultFlight").value,
        default_origin: document.getElementById("impDefaultOrigin").value,
        default_destination: document.getElementById("impDefaultDest").value,
      });
      showImportPreview(res.records, res.warnings, "manual_import");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function setSelectedImage(file) {
    state.selectedImageFile = file;
    const drop = document.getElementById("imgPreviewDrop");
    const reader = new FileReader();
    reader.onload = () => {
      drop.innerHTML = `<div>已选择截图：<strong>${esc(file.name || "剪贴板图片")}</strong></div><img src="${reader.result}" alt="preview"/>`;
    };
    reader.readAsDataURL(file);
  }

  async function handleParseImage() {
    if (!state.selectedImageFile) return showToast("请先选择或粘贴一张截图", "error");
    const btn = document.getElementById("btnParseImage");
    btn.disabled = true;
    btn.textContent = "⏳ Gemini 正在识别截图...";
    try {
      const fd = new FormData();
      fd.append("file", state.selectedImageFile);
      fd.append("default_flight_no", document.getElementById("impImgFlight").value || "");
      const res = await window.AeroAPI.parseImage(fd);
      if (!res.ok) {
        showToast(res.error, "error", 5000);
        showImportPreview([], [res.error], "ai_vision_import");
      } else {
        showToast(`Gemini 成功识别 ${res.parsed_count} 条记录！`, "success");
        showImportPreview(res.records, [], "ai_vision_import");
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.innerHTML = "<ap-icon name='dots'></ap-icon> Gemini 识图解析";
    }
  }

  async function handleCommitImport() {
    if (!state.pendingImportRecords.length) return;
    try {
      const res = await window.AeroAPI.commitImport(state.pendingImportRecords, state.pendingImportSource);
      showToast(`导入成功！新增 ${res.inserted} 条，更新 ${res.updated} 条`, "success");
      const firstFn = state.pendingImportRecords[0].flight_no;
      state.pendingImportRecords = [];
      document.getElementById("importPreviewArea").classList.add("hidden");
      await refreshStatsPill();
      await Promise.all([loadPopularFlights(), loadPopularRoutes()]);
      if (firstFn) state.currentFlight = firstFn;
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // ==================== TAB 5: AI CHAT & SETTINGS ====================
  async function sendChatMessage() {
    const input = document.getElementById("chatInput");
    const text = input.value.trim();
    if (!text) return;
    input.value = "";

    const msgBox = document.getElementById("chatMessages");
    state.chatHistory.push({ role: "user", content: text });
    msgBox.insertAdjacentHTML(
      "beforeend",
      `<div class="chat-bubble user"><div class="chat-meta">我</div><div>${esc(text)}</div></div>`
    );

    const loadingId = "chat-loading-" + Date.now();
    msgBox.insertAdjacentHTML(
      "beforeend",
      `<div class="chat-bubble assistant" id="${loadingId}"><div class="chat-meta">AeroPattern AI 顾问</div><div class="muted">正在检索本地数据库统计并思考...</div></div>`
    );
    msgBox.scrollTop = msgBox.scrollHeight;

    try {
      const prov = document.getElementById("chatProviderSelect").value || null;
      const res = await window.AeroAPI.chatAI({
        messages: state.chatHistory,
        include_demo: state.includeDemo,
        provider: prov,
      });
      const bubble = document.getElementById(loadingId);
      if (!res.ok) {
        bubble.innerHTML = `<div class="chat-meta">提示</div><div style="color:var(--gold)">${esc(res.error)}</div>`;
      } else {
        state.chatHistory.push({ role: "assistant", content: res.content });
        bubble.innerHTML = `
          <div class="chat-meta">
            ${esc(res.provider_label)} (${esc(res.model)}) · ${res.latency_ms} ms
            ${res.grounding_used ? " · ✅ 已关联本地统计事实" : ""}
          </div>
          <div class="markdown-body">${renderMarkdown(res.content)}</div>`;
      }
      msgBox.scrollTop = msgBox.scrollHeight;
    } catch (err) {
      const bubble = document.getElementById(loadingId);
      if (bubble) bubble.innerHTML = `<div style="color:var(--rose)">请求失败：${esc(err.message)}</div>`;
    }
  }

  async function handleSaveSettings() {
    const payload = {
      ai: {
        active_provider: document.getElementById("setActiveProvider").value,
        enable_fallback: document.getElementById("setEnableFallback").checked,
        providers: {},
      },
      collector: {
        in_app_auto_collect: document.getElementById("setInAppAutoCollect").checked,
        interval_minutes: Math.max(5, Number(document.getElementById("setIntervalMin").value || 30)),
        retention_days: Math.max(0, Number(document.getElementById("setRetentionDays").value ?? 30)),
      },
    };
    ["deepseek", "qwen", "gemini"].forEach((pid) => {
      payload.ai.providers[pid] = {
        api_key: document.getElementById(`key-${pid}`).value.trim(),
        model: document.getElementById(`model-${pid}`).value.trim(),
        base_url: document.getElementById(`url-${pid}`).value.trim(),
      };
    });
    try {
      await window.AeroAPI.saveSettings(payload);
      showToast("设置已安全保存至本地 data/settings.json", "success");
      await loadSettingsAndMeta();
    } catch (err) {
      showToast(`保存失败：${err.message}`, "error");
    }
  }

  async function handleTestProvider(pid, btn) {
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "测试中...";
    try {
      const res = await window.AeroAPI.testAIProvider(pid);
      if (res.ok) {
        showToast(`${pid} 连通成功！模型 ${res.model} · 延迟 ${res.latency_ms} ms`, "success", 4500);
      } else {
        showToast(`${pid} 连通失败：${res.error}`, "error", 5500);
      }
    } catch (err) {
      showToast(`测试异常：${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
