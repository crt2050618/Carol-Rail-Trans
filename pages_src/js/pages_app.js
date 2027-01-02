/* AeroPattern 0-Cost Mobile Online Edition (Pure Client-Side Analytics on GitHub Pages) */
(() => {
  const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
  const CN_AIRLINES = new Set([
    "CA", "MU", "CZ", "HU", "3U", "ZH", "MF", "HO", "FM", "SC", "EU", "9C",
    "GS", "JD", "PN", "KN", "GJ", "KY", "TV", "DR", "AQ", "QW", "UQ", "DZ",
    "BK", "RY", "GX", "GT", "8L", "A6", "G5", "GY", "JR", "Y8", "NS",
    "CX", "HX", "UO", "NX", "BR", "CI", "JX", "LD", "O3",
  ]);
  const CN_AIRPORTS = new Set([
    "PEK", "PKX", "SHA", "PVG", "CAN", "SZX", "CTU", "TFU", "CKG", "KMG",
    "XIY", "HGH", "NKG", "XMN", "WUH", "CSX", "TAO", "CGO", "DLC", "SHE",
    "HRB", "URC", "SYX", "HAK", "TSN", "FOC", "NNG", "KWE", "TYN", "TNA",
    "HFE", "KHN", "WNZ", "NGB", "CZX", "WUX", "CGQ", "LHW", "INC", "XNN",
    "LXA", "HKG", "MFM", "TPE", "KHH", "EHU", "BHY", "XFN", "YNT",
    "SJW", "ZUH", "JJN", "YTY", "NTG", "LJG", "JHG", "KWL", "BAV", "YIW",
    "SWA", "HNY", "DYG", "ZHA", "MIG", "YIH", "LYI", "WEH", "MDG", "NDG",
    "KHG", "KRL", "AKU", "HLD",
  ]);
  const cnRouteTier = (o, d) => {
    const ho = CN_AIRPORTS.has(o);
    const hd = CN_AIRPORTS.has(d);
    if (ho && hd) return 2;
    if (ho || hd) return 1;
    return 0;
  };
  const PALETTE = ["#38bdf8", "#10b981", "#f59e0b", "#a78bfa", "#fb7185", "#2dd4bf", "#60a5fa", "#f97316"];

  const state = {
    bundle: null,
    records: new AeroFlightStore(),
    flightNumbers: new Set(),
    regCounts: new Map(),
    activeTab: "flight",
    currentFlight: "",
    currentReg: "",
    currentRegType: "",
    charts: new Map(), // id -> { inst, render }
    authApiBase: "",
    authToken: localStorage.getItem("aeropattern_cloud_token") || "",
    authUser: localStorage.getItem("aeropattern_cloud_user") || "",
    cloudVault: null,
  };

  // ==================== Helpers ====================
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function toast(msg) {
    const box = document.getElementById("toastBox");
    const el = document.createElement("div");
    el.className = "toast-msg";
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => el.remove(), 2800);
  }

  function getTheme() {
    return document.documentElement.getAttribute("data-theme") || "dark";
  }

  function applyTheme(t) {
    const mode = t === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", mode);
    localStorage.setItem("aeropattern_pages_theme", mode);
    document.getElementById("btnThemeToggle").innerHTML = mode === "dark" ? '<ap-icon name="sun"></ap-icon>' : '<ap-icon name="moon"></ap-icon>';
    rethemeCharts();
  }

  function chartTokens() {
    const isDark = getTheme() === "dark";
    return {
      isDark,
      text: isDark ? "#e2eeff" : "#1e293b",
      muted: isDark ? "#8ea4c2" : "#64748b",
      split: isDark ? "rgba(148,163,184,0.14)" : "rgba(15,23,42,0.08)",
      tipBg: isDark ? "rgba(15,25,43,0.96)" : "rgba(255,255,255,0.98)",
      tipBorder: isDark ? "rgba(56,189,248,0.4)" : "rgba(15,23,42,0.14)",
      heatZero: isDark ? "#132036" : "#eef3f9",
      heatLow: isDark ? "#0c4a6e" : "#bae6fd",
      heatMid: isDark ? "#0284c7" : "#38bdf8",
      heatHigh: isDark ? "#38bdf8" : "#0b5ed7",
    };
  }

  // Loading the chart library must not block a flight lookup or its photo.
  // A second query can replace the chart container before the script arrives.
  const waitingCharts = new Map();
  document.getElementById("chartEngine")?.addEventListener("load", () => {
    for (const [id, {dom, buildOpt}] of waitingCharts) {
      if (document.getElementById(id) === dom) mountChart(id, buildOpt);
    }
    waitingCharts.clear();
  }, {once:true});

  function mountChart(id, buildOpt) {
    const dom = document.getElementById(id);
    if (!dom) return;
    if (typeof echarts === "undefined") {
      waitingCharts.set(id, {dom, buildOpt});
      return;
    }
    let entry = state.charts.get(id);
    if (entry && entry.inst.getDom() !== dom) {
      entry.inst.dispose();
      entry = null;
    }
    const inst = entry ? entry.inst : echarts.init(dom);
    const render = () => {
      inst.setOption(buildOpt(chartTokens(), inst), true);
      inst.resize();
    };
    state.charts.set(id, { inst, render });
    render();
  }

  function rethemeCharts() {
    for (const { render } of state.charts.values()) {
      try { render(); } catch {}
    }
  }

  function resizeCharts() {
    for (const { inst, render } of state.charts.values()) {
      try { inst.getDom().id === "mChartRoute" ? render() : inst.resize(); } catch {}
    }
  }
  window.addEventListener("resize", resizeCharts);

  function weekdayIndex(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    const jsDay = new Date(y, m - 1, d).getDay(); // 0=Sun..6=Sat
    return (jsDay + 6) % 7; // 0=Mon..6=Sun
  }

  function acInfo(code) {
    const ref = flightMeta()?.aircraft_ref?.[code];
    if (ref) return { code, ...ref };
    const wb = /^(A33|A34|A35|A38|B74|B76|B77|B78)/.test(code || "");
    return { code: code || "?", name: code || "未知", short: code || "未知", is_widebody: wb };
  }

  function apName(code) {
    return flightMeta()?.airports?.[code]?.name || code || "-";
  }

  function airlineName(code) {
    return flightMeta()?.airlines?.[code] || code || "未知航司";
  }

  function renderMd(md) {
    const lines = esc(md || "").split(/\r?\n/);
    let html = "";
    let inUl = false;
    const fmt = (s) => s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
    for (const raw of lines) {
      const l = raw.trim();
      if (!l) { if (inUl) { html += "</ul>"; inUl = false; } continue; }
      if (/^#{1,4}\s+/.test(l)) {
        if (inUl) { html += "</ul>"; inUl = false; }
        html += `<h4>${fmt(l.replace(/^#+\s+/, ""))}</h4>`;
      } else if (/^([-*•]|\d+\.)\s+/.test(l)) {
        if (!inUl) { html += "<ul>"; inUl = true; }
        html += `<li>${fmt(l.replace(/^([-*•]|\d+\.)\s+/, ""))}</li>`;
      } else {
        if (inUl) { html += "</ul>"; inUl = false; }
        html += `<p>${fmt(l)}</p>`;
      }
    }
    if (inUl) html += "</ul>";
    return html;
  }

  // ==================== Load Bundle ====================
  function showFreshness() {
    if (!state.bundle) return;
    const { cloud_status: cs, stats } = state.bundle;
    const last = cs?.last_run_bjt || "";
    const age = Math.floor((Date.now() - Date.parse(last)) / 60000);
    const stamp = last.replace("T", " ").slice(5, 16);
    const label = !Number.isFinite(age) ? "采集时间未知"
      : age >= 20 ? `采集延迟 · ${age} 分钟前` : `上次采集 ${stamp}`;
    document.getElementById("cloudFreshnessText").textContent =
      `${label} · 真实 ${stats.total_records} 条 (${stats.days_stored} 天)`;
  }

  let pending, retryTimer;
  function checkUpdates() {
    showFreshness();
    if (!document.hidden) loadBundle(true);
  }
  function loadBundle(checkOnly = false) {
    if (!pending) {
      clearTimeout(retryTimer);
      pending = refresh(checkOnly).finally(() => { pending = null; });
    }
    return pending;
  }
  function syncLabel(message) {
    document.querySelector(".brand-badge").textContent = message;
  }
  function cacheStatus(stale) {
    document.getElementById("cacheWarning").hidden = !stale;
    syncLabel(stale ? (state.bundle ? "上次数据" : "连接失败") : "云端在线");
  }
  // A cold start may have a verified history for a single number while
  // the full snapshot is still loading. Never expose it as a route, a
  // registration history or a snapshot suitable for the offline cache.
  let firstIndex, firstResult, requested, firstController;
  // A completed download can refresh the result while the next query is being typed.
  let editingFlight = false;
  const flightMeta = () => state.bundle || firstIndex;
  function initialQuery() {
    const params = new URLSearchParams(location.search);
    const input = params.get("flight") || "";
    const selected = /^[A-Z0-9]{2,12}$/.test(input) ? input : "";
    const leg = selected && params.has("from") && params.has("to")
      ? {origin:params.get("from"), destination:params.get("to")} : null;
    return {fn:selected || AeroLibrary.latest(), record:false, leg};
  }

  function firstIndexReady(index) {
    if (state.bundle || (firstResult && !requested)) return;
    firstIndex = index;
    renderRadarStatus();
    if (state.activeTab === "route") renderRouteCompare();
    const query = requested || initialQuery();
    if (query.fn) requestFlight(query);
  }

  async function requestFlight(query) {
    requested = query;
    firstController?.abort();
    firstResult = null;
    const area = document.getElementById("flightResultArea");
    area.innerHTML = '<div class="card empty-box">正在核对该航班的历史记录…</div>';
    if (!firstIndex) return;
    const controller = firstController = new AbortController();
    const timer = setTimeout(() => controller.abort(), 42000);
    try {
      const data = await AeroSnapshots.byFlight(firstIndex, query.fn, controller.signal);
      if (!data || state.bundle || controller.signal.aborted || requested !== query) return;
      firstResult = data;
      requested = null;
      AeroLibrary.setModels(firstIndex.aircraft_ref);
      document.getElementById("cloudFreshnessText").textContent = "已核验当前航班，正在同步其余航班";
      renderFlight(data.number, query.record, query.leg, true);
    } catch {
      // A missing, stale or corrupt group must never produce a false "no flights".
      // The original all-day loader will handle the same request.
    } finally { clearTimeout(timer); }
  }

  async function refresh(checkOnly) {
    try {
      if (!state.bundle) {
        const saved = await AeroSnapshots.restore();
        if (saved) display(saved);
      }
      if (!checkOnly || !state.bundle) syncLabel("核对中");
      const data = await AeroSnapshots.latest(state.bundle, checkOnly, syncLabel, firstIndexReady);
      if (data && data.generated_at_bjt !== state.bundle?.generated_at_bjt) {
        display(data);
        void AeroSnapshots.persist(data);
      }
      cacheStatus(false);
      showFreshness();
      return true;
    } catch {
      cacheStatus(true);
      if (!state.bundle && firstResult) {
        document.getElementById("cloudFreshnessText").textContent = "当前航班已核验，其余数据同步失败，稍后重试";
      } else if (!state.bundle) {
        document.getElementById("cloudFreshnessText").textContent = "尚未取得航班数据";
        document.getElementById("flightResultArea").innerHTML =
          '<div class="card empty-box">未能读取航班数据，请联网后点击顶部刷新按钮。</div>';
      }
      retryTimer = setTimeout(checkUpdates, 30000);
      return false;
    }
  }
  function display(data) {
    const background = !!state.bundle;
    firstController?.abort();
    const query = requested;
    firstIndex = firstResult = requested = firstController = null;
    state.bundle = data;
    // Older snapshots do not yet carry the shared airport priority list.
    for (const code of data.priority_airports || []) {
      if (/^[A-Z]{3}$/.test(code)) CN_AIRPORTS.add(code);
    }
    AeroLibrary.setModels(data.aircraft_ref);
    state.authApiBase = (data.auth_api_base || "").trim().replace(/\/+$/, "");
    state.records = AeroFlightStore.from(data);

    showFreshness();
    populateDatalists();
    renderHotRoutes();
    renderLiveryGallery();
    renderRecentRegs();
    renderCloudOverview();
    if (!background) refreshMobileAuthUI();

    if (state.activeTab === "route") renderRouteCompare();
    if (state.activeTab === "aircraft") renderReg(state.currentReg || "B-2002", state.currentRegType);
    const target = query || (state.currentFlight ? {fn:state.currentFlight} : initialQuery());
    const firstFlight = target.fn || firstSuggestion();
    if (firstFlight) renderFlight(firstFlight, target.record, target.leg, true);
    else document.getElementById("flightResultArea").innerHTML = `<div class="card empty-box">云端尚在首次积累数据，稍后刷新查看。</div>`;
  }

  function populateDatalists() {
    state.flightNumbers = new Set(Object.keys(state.bundle.awaiting_aircraft || {}));
    for (const [fn, items] of Object.entries(state.bundle.board_departures || {})) {
      if (AeroView.departures(items).length) state.flightNumbers.add(fn);
    }
    for (const [fn, items] of Object.entries(state.bundle.board_cancellations || {})) {
      if (AeroView.cancellations(items).length) state.flightNumbers.add(fn);
    }
    state.regCounts = new Map(Object.keys(state.bundle.fleet || {}).map(reg => [reg, 0]));
    state.records.forEach((fn, o, d, ac, reg) => {
      state.flightNumbers.add(fn);
      if (reg) state.regCounts.set(reg, (state.regCounts.get(reg) || 0) + 1);
    });
    // Match against the complete inventory, while keeping the DOM small.
    function suggestions(prefix, values) {
      const field = document.getElementById(prefix + "Input");
      const list = document.getElementById(prefix + "Datalist");
      const sorted = [...values].sort();
      field.oninput = () => {
        const needle = field.value.toUpperCase().replace(/[\s-]/g, "");
        const options = [];
        for (const value of sorted) {
          if (!needle || value.replace("-", "").startsWith(needle)) options.push(value);
          if (options.length === 60) break;
        }
        list.innerHTML = options.map(v => `<option value="${esc(v)}">`).join("");
      };
      field.oninput();
    }
    suggestions("flight", state.flightNumbers);
    suggestions("reg", state.regCounts.keys());

    const aps = Object.entries(state.bundle.airports || {});
    document.getElementById("airportDatalist").innerHTML = aps
      .map(([c, info]) => `<option value="${esc(c)}">${esc(info.name)} (${esc(info.city)})</option>`)
      .join("");
  }

  // ==================== Tab 1: Flight Analysis ====================
  function firstSuggestion() {
    const map = new Map();
    state.records.forEach((fn, origin, destination, ac, reg, airline, wb) => {
      let item = map.get(fn);
      if (!item) {
        item = {airline, origin, destination, count:0, wb:0};
        map.set(fn, item);
      }
      item.count++;
      item.wb += wb;
      if (!item.origin && origin) { item.origin = origin; item.destination = destination; }
    });
    let best = "", high = -1;
    for (const [fn, a] of map) {
      const score = (a.origin ? 20 : 0) + cnRouteTier(a.origin, a.destination) * 25
        + (CN_AIRLINES.has(a.airline) ? 18 : 0) + (a.wb ? 8 : 0) + a.count * 5;
      if (score > high || (score === high && fn.localeCompare(best) < 0)) {
        high = score; best = fn;
      }
    }
    return best;
  }

  function analyzeFlightLocal(flightNo, days, leg = null, records = state.records) {
    const fn = (flightNo || "").trim().toUpperCase().replace(/\s+/g, "");
    const today = AeroView.dayAt(0), cutoff = AeroView.dayAt(1-days);
    const all = records instanceof AeroFlightStore
      ? records.select(number => number === fn, cutoff, today)
      : records.filter(r => r.flight_no === fn && r.flight_date >= cutoff && r.flight_date <= today);
    all.sort((a,b) => b.flight_date.localeCompare(a.flight_date));
    const {legs,rows} = AeroView.choose(all,leg);

    if (!rows.length) return { found:false, flight_no:fn, legs };

    const total = rows.length;
    let known = 0;
    const acCounts = new Map();
    const regCounts = new Map();
    const wdMatrix = WEEKDAYS.map((label, i) => ({ weekday: i, label, total: 0, counts: {} }));
    let wbCount = 0;

    for (const r of rows) {
      if (r.registration) regCounts.set(r.registration, (regCounts.get(r.registration) || 0) + 1);
      if (!r.actual_aircraft || r.actual_aircraft === "UNKNOWN") continue;
      known++;
      acCounts.set(r.actual_aircraft, (acCounts.get(r.actual_aircraft) || 0) + 1);
      if (r.is_widebody) wbCount++;
      const wd = weekdayIndex(r.flight_date);
      wdMatrix[wd].total++;
      wdMatrix[wd].counts[r.actual_aircraft] = (wdMatrix[wd].counts[r.actual_aircraft] || 0) + 1;
    }

    const dist = [...acCounts.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([code, count]) => ({
        code,
        ...acInfo(code),
        count,
        pct: Math.round((count * 1000) / known) / 10,
      }));
    const dominant = dist[0] || {code:"UNKNOWN",name:"待核",short:"待核",pct:null};
    const wbRate = known ? Math.round((wbCount * 1000) / known) / 10 : null;

    let streakDays = 0;
    const streakAc = rows[0].actual_aircraft;
    for (const r of rows) {
      if (r.actual_aircraft === streakAc) streakDays++;
      else break;
    }

    const origin = rows[0].origin, dest = rows[0].destination;
    const sample = new Set(rows.filter(r => r.actual_aircraft && r.actual_aircraft !== "UNKNOWN").map(r => r.flight_date)).size;
    const ratings = firstResult?.ratings || flightMeta().ratings;
    const rating = ratings?.[fn+"|"+origin+"|"+dest]?.[sample];
    const [score,grade,recommend] = rating || [null,"",null];
    const gradeLabel = !origin || !dest ? "航段待核" : grade ? {S:"高度一致", A:"较稳定", B:"有变化", C:"波动较大"}[grade] :
      sample < 7 ? "样本不足" : "评分待更新";
    const regs = [...regCounts.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([reg, count]) => ({
        reg,
        count,
        fleet: flightMeta().fleet?.[reg] || null,
        ac: rows.find((r) => r.registration === reg)?.actual_aircraft || "",
      }));

    const liveries = regs.filter((x) => x.fleet?.is_special_livery);
    const verdict = !origin || !dest ? "已记录飞机观测，暂不判断具体航段的执飞规律。" : !known ? "机型待核，暂无宽体率。" : `近 ${days} 天云端共捕获 ${fn} 真实执飞 ${total} 班，其中 ${known} 条机型已知。主力机型 ${dominant.name} (${dominant.code}，占 ${dominant.pct}%)，宽体率 ${wbRate}%，最近连续 ${streakDays} 条记录由 ${AeroLibrary.model(streakAc)} 执飞${
      liveries.length ? `；🎨 出现彩绘/明星机：${liveries.map((l) => `${l.reg}(${l.fleet.livery_name})`).join("、")}` : ""
    }。`;

    return {
      found: true,
      flight_no: fn,
      days,
      airline_iata: rows[0].airline_iata,
      airline_name: airlineName(rows[0].airline_iata),
      origin,
      dest,
      total,
      dominant,
      wbRate,
      streakAc,
      streakDays,
      score,
      grade, gradeLabel, sample, legs, recommend,
      dist,
      topCodes: dist.slice(0, 6).map((d) => d.code),
      wdMatrix,
      regs,
      liveries,
      verdict,
      rows,
    };
  }

  function renderFlight(flightNo, record = false, leg = null, fromSync = false) {
    let fn = (flightNo || "").trim().toUpperCase().replace(/\s+/g, "");
    if (!fn) return;
    if (record && !fromSync) editingFlight = false;
    if (!state.bundle && firstResult?.number !== fn) {
      return requestFlight({fn, record, leg});
    }
    const call = fn.match(/^([A-Z]{3})(\d{1,5}[A-Z]?)$/);
    if (state.bundle && call && !state.flightNumbers.has(fn)) {
      fn = AeroSnapshots.operatorAlias(state.bundle, call) || fn;
    }
    if (record) AeroLibrary.remember(fn);
    if (!leg && !record && fn === state.currentFlight) leg = state.currentLeg;
    state.currentFlight = fn;
    if (!editingFlight) document.getElementById("flightInput").value = fn;
    const days = Number(document.getElementById("flightDays").value || 30);
    const d = analyzeFlightLocal(fn, days, leg, state.bundle ? state.records : firstResult.records);
    const awaiting = flightMeta()?.awaiting_aircraft?.[fn];
    const arrivals = !d.found && AeroView.movements(awaiting, days, leg);
    const board = flightMeta()?.board_departures?.[fn];
    const takeoffs = !d.found && AeroView.departures(board, leg);
    const notices = flightMeta()?.board_cancellations?.[fn];
    const cancelled = !d.found && AeroView.cancellations(notices, leg);
    const hasBoard = !d.found && (arrivals.length || takeoffs.length || cancelled.length);
    if (!d.found && d.legs?.length && !hasBoard) {
      toast("该航段在当前窗口无记录，已切换到有记录的航段");
      return renderFlight(fn, false, AeroView.leg(d.legs[0]));
    }
    state.currentLeg = d.found ? {origin:d.origin, destination:d.dest} : (hasBoard ? leg : null);
    const area = document.getElementById("flightResultArea");

    if (!d.found) {
      if (hasBoard) {
        const carrier = fn.slice(0,2);
        return AeroView.arrivalsOnly(area, fn, arrivals, airlineName(carrier), flightMeta().airline_icao?.[carrier],
          flightMeta().cz_context, takeoffs, cancelled);
      }
      area.innerHTML = `
        <div class="card empty-box">
          <h3>云端近 ${days} 天暂未捕获 ${esc(fn)}</h3>
          <p class="text-sm">可能是采集时段或接收站覆盖有限。可调整统计窗口，或去外部雷达查看。</p>
          <div class="btn-row" style="justify-content:center; margin-top:10px;">
            <a class="ext-link" href="https://www.flightradar24.com/data/flights/${encodeURIComponent(fn.toLowerCase())}" target="_blank" rel="noopener"><ap-icon name="radar"></ap-icon> FR24 查 ${esc(fn)}</a>
            <a class="ext-link" href="https://www.flightera.net/en/flight/${encodeURIComponent(fn)}" target="_blank" rel="noopener"><ap-icon name="chart"></ap-icon> Flightera 历史</a>
          </div>
        </div>`;
      return;
    }

    area.innerHTML = `
      <section class="card av-hero">
        <div class="flight-summary">
          <div class="av-flight"></div>
          <aside class="today-plane"></aside>
        </div>
      </section>
      <div class="card mt-12">
        <div class="kpi-grid mt-12">
          <div class="kpi-box">
            <div class="kpi-label">主力机型</div>
            <div class="kpi-val mono" style="color:var(--accent)">${esc(d.dominant.short)}</div>
            <div class="kpi-sub">${esc(d.dominant.code)} · ${d.sample ? "占 "+d.dominant.pct+"%" : "待核"}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">宽体机率</div>
            <div class="kpi-val mono" style="color:${d.wbRate >= 70 ? "var(--emerald)" : "var(--text)"}">${d.wbRate == null ? "—" : d.wbRate+"%"}</div>
            <div class="kpi-sub">${!d.sample ? "待核" : d.dominant.is_widebody ? "宽体主力" : "窄体主力"}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">稳定度</div>
            <div class="kpi-val mono">${d.score ?? "—"}</div>
            <div class="kpi-sub">${d.grade ? esc(d.grade)+" 级 · " : ""}${esc(d.gradeLabel)}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">真实样本</div>
            <div class="kpi-val mono">${d.total} 班</div>
            <div class="kpi-sub">连续 ${d.streakDays} 条记录 ${esc(AeroLibrary.model(d.streakAc))}</div>
          </div>
        </div>

        ${d.liveries.length ? `<div class="callout gold mt-12"><ap-icon name="paint"></ap-icon> <strong>彩绘/明星机出没：</strong>${d.liveries.map((l) => `${esc(l.reg)} (${esc(l.fleet.livery_name)})`).join(" · ")}</div>` : ""}

        <div class="callout mt-12">${esc(d.verdict)}</div>
            <div class="btn-row mt-8">
              <a class="ext-link" href="https://www.flightradar24.com/data/flights/${encodeURIComponent(d.flight_no.toLowerCase())}" target="_blank" rel="noopener">FR24 详情 ↗</a>
              <a class="ext-link" href="https://www.flightera.net/en/flight/${encodeURIComponent(d.flight_no)}" target="_blank" rel="noopener">Flightera ↗</a>
            </div>


        <div class="btn-row mt-10">
          <button class="btn btn-accent btn-sm" id="btnMobileAiFlight" type="button"><ap-icon name="dots"></ap-icon> AI 深度研判（使用本机 Key）</button>
        </div>
        <div id="mobileAiOut" class="md-box mt-10"></div>
      </div>

      <div class="charts-two mt-12">
        <div class="card">
          <div class="card-head">
            <h3><ap-icon name="calendar"></ap-icon> 星期执飞热力图</h3>
            <span class="text-xs muted">近 ${d.days} 天各星期几累计次数</span>
          </div>
          <div id="mChartHeatmap" class="chart-box"></div>
        </div>
        <div class="card">
          <div class="card-head"><h3><ap-icon name="ring"></ap-icon> 机型占比分布</h3></div>
          <div id="mChartDonut" class="chart-box"></div>
        </div>
      </div>

      <div class="card mt-12">
        <div class="card-head">
          <h3><ap-icon name="chart"></ap-icon> 每日执飞时间线</h3>
          <span class="text-xs muted">高柱=宽体 / 低柱=窄体</span>
        </div>
        <div id="mChartTimeline" class="chart-box-sm"></div>
      </div>

      <div class="card mt-12">
        <div class="card-head"><h3><ap-icon name="plane"></ap-icon> 执飞机号与真实台账</h3></div>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>日期</th><th>星期</th><th>航线</th><th>机型</th><th>机号</th><th>来源</th></tr>
            </thead>
            <tbody>
              ${d.rows
                .map(
                  (r) => `
                <tr>
                  <td class="mono">${esc(r.flight_date)}</td>
                  <td>${WEEKDAYS[weekdayIndex(r.flight_date)]}</td>
                  <td class="mono">${r.origin && r.destination ? esc(r.origin) + "→" + esc(r.destination) : "航段待核"}</td>
                  <td><strong class="mono">${esc(AeroLibrary.model(r.actual_aircraft, r.registration, r.flight_date))}</strong> ${r.is_widebody ? `<span class="badge badge-real">宽体</span>` : ""}</td>
                  <td>${r.registration ? `<button class="link-btn mono" data-jump-reg="${esc(r.registration)}" data-type="${esc(r.actual_aircraft || "")}">${esc(r.registration)}</button>` : r.source === "trip_history" ? "机号待补充" : "-"}</td>
                  <td${r.source === "trip_history" ? ' title="起降以实际承运航司为准，机型核对采用 Trip.com 已到达记录，部分数据由 VariFlight 提供。"' : ""}>${esc(({airline_hna:"航司动态",airline_3u:"川航实况",airline_cz:"南航实况",airline_tv:"藏航联合核验",verified_history:"历史实飞核验",trip_history:r.source === "trip_history" ? AeroLibrary.equipmentLabel(r.flight_no || d.flight_no) : "",airport_ctu:"双流机场与雷达",airport_hyn:"台州机场",airport_syx:"三亚凤凰机场",airport_hak:"海口美兰机场与雷达",airport_xmn:"厦门高崎机场与雷达",airport_hgh:"杭州萧山机场与雷达",adsb_trace:"归档轨迹",radar_segment:"雷达连续观测",adsb_lol:"ADS-B 空中观测",adsb_fi:"ADS-B 空中观测",airplanes_live:"ADS-B 空中观测",opensky:"ADS-B 空中观测"})[r.source] || "云端记录")}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    AeroView.mount(area, {
      resetCalendar:record, fn:d.flight_no, iata:d.airline_iata, icao:flightMeta().airline_icao?.[d.airline_iata], name:d.airline_name,
      legs:d.legs, origin:d.origin, destination:d.dest, from:apName(d.origin), to:apName(d.dest),
      rows:d.rows, days, awaiting, czContext:flightMeta()?.cz_context,
      landingTimes:flightMeta()?.landing_times?.[fn], departures:board, cancellations:notices,
      sample:d.sample, model:d.dominant.short, ratio:d.dominant.pct, wb:d.wbRate,
      source:"云端记录 · "+d.total+" 条", base:state.authApiBase || flightMeta().auth_api_base || "", publicSnapshot:true
    }, selected => renderFlight(fn, false, selected));
    area.querySelectorAll("[data-jump-reg]").forEach((b) =>
      b.addEventListener("click", () => {
        switchTab("aircraft", b.dataset.jumpReg, b.dataset.type);
      })
    );
    document.getElementById("btnMobileAiFlight")?.addEventListener("click", () => runMobileAiForFlight(d));

    // Charts
    const heatPts = [];
    let maxV = 1;
    d.topCodes.forEach((ac, y) => {
      d.wdMatrix.forEach((w, x) => {
        const v = w.counts[ac] || 0;
        if (v > maxV) maxV = v;
        heatPts.push([x, y, v]);
      });
    });

    mountChart("mChartHeatmap", (t) => ({
      backgroundColor: "transparent",
      tooltip: {
        backgroundColor: t.tipBg,
        borderColor: t.tipBorder,
        textStyle: { color: t.text },
        formatter: (p) => {
          const w = d.wdMatrix[p.value[0]];
          const ac = esc(AeroLibrary.model(d.topCodes[p.value[1]]));
          const cnt = p.value[2];
          const pct = w.total ? Math.round((cnt * 100) / w.total) : 0;
          return `<strong>${w.label} · ${ac}</strong><br/>所有${w.label}累计 ${w.total} 班<br/>其中 ${ac} 执飞 <strong>${cnt} 次</strong> (${pct}%)`;
        },
      },
      grid: { top: 16, right: 12, bottom: 26, left: 4, containLabel: true },
      xAxis: { type: "category", data: WEEKDAYS, axisLabel: { color: t.text, fontSize: 11 }, axisLine: { lineStyle: { color: t.split } } },
      yAxis: { type: "category", data: d.topCodes.map(AeroLibrary.model), axisLabel: { color: t.text, fontWeight: 700, fontSize: 11 }, axisLine: { lineStyle: { color: t.split } } },
      visualMap: { min: 0, max: maxV, show: false, inRange: { color: [t.heatZero, t.heatLow, t.heatMid, t.heatHigh] } },
      series: [{
        type: "heatmap",
        data: heatPts,
        itemStyle: { borderRadius: 5, borderColor: t.isDark ? "#0f192b" : "#fff", borderWidth: 2 },
        label: { show: true, formatter: (p) => (p.value[2] > 0 ? `${p.value[2]}次` : ""), color: t.isDark ? "#f8fafc" : "#0f172a", fontSize: 11, fontWeight: 700 },
      }],
    }));

    mountChart("mChartDonut", (t) => ({
      backgroundColor: "transparent",
      tooltip: { trigger: "item", backgroundColor: t.tipBg, borderColor: t.tipBorder, textStyle: { color: t.text } },
      legend: { bottom: 0, textStyle: { color: t.muted, fontSize: 11 } },
      series: [{
        type: "pie",
        radius: ["45%", "72%"],
        center: ["50%", "42%"],
        label: { color: t.text, formatter: "{d}%", fontWeight: 700 },
        data: d.dist.map((x, i) => ({ name: x.short, value: x.count, itemStyle: { color: PALETTE[i % PALETTE.length] } })),
      }],
    }));

    const chrono = [...d.rows].reverse();
    const colorMap = {};
    d.topCodes.forEach((c, i) => (colorMap[c] = PALETTE[i % PALETTE.length]));
    mountChart("mChartTimeline", (t) => ({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        backgroundColor: t.tipBg,
        borderColor: t.tipBorder,
        textStyle: { color: t.text },
        formatter: (ps) => {
          const r = ps[0]?.data?.raw;
          return r ? `<strong>${r.flight_date} (${WEEKDAYS[weekdayIndex(r.flight_date)]})</strong><br/>机型：${esc(AeroLibrary.model(r.actual_aircraft, r.registration, r.flight_date))} ${r.actual_aircraft === "UNKNOWN" ? "(待核)" : r.is_widebody ? "(宽体)" : "(窄体)"}<br/>机号：${r.registration || "-"}` : "";
        },
      },
      grid: { top: 20, right: 12, bottom: 28, left: 46 },
      xAxis: { type: "category", data: chrono.map((r) => r.flight_date.slice(5)), axisLabel: { color: t.muted, fontSize: 10 } },
      yAxis: {
        type: "value",
        min: 0,
        max: 2.3,
        interval: 1,
        axisLabel: { color: t.muted, formatter: (v) => (v === 2 ? "宽体" : v === 1 ? "窄体" : "") },
        splitLine: { lineStyle: { color: t.split, type: "dashed" } },
      },
      series: [{
        type: "bar",
        barMaxWidth: 20,
        data: chrono.map((r) => ({
          value: r.is_widebody ? 2 : 1,
          raw: r,
          itemStyle: { color: colorMap[r.actual_aircraft] || "#94a3b8", borderRadius: [5, 5, 0, 0] },
        })),
      }],
    }));
  }

  // ==================== Tab 2: Route Comparison ====================
  function renderHotRoutes() {
    const rtMap = new Map();
    state.records.forEach((fn, origin, dest, ac, reg, airline, wide) => {
      if (!origin || !dest) return;
      const key = `${origin}-${dest}`;
      let it = rtMap.get(key);
      if (!it) { it = {origin, dest, flights:new Set(), count:0, wb:0}; rtMap.set(key, it); }
      it.flights.add(fn);
      it.count++;
      it.wb += wide;
    });
    const sorted = [...rtMap.values()]
      .sort((a, b) => {
        const ta = cnRouteTier(a.origin, a.dest);
        const tb = cnRouteTier(b.origin, b.dest);
        return tb - ta || b.flights.size - a.flights.size || b.wb - a.wb || b.count - a.count;
      })
      .slice(0, 18);
    const wrap = document.getElementById("hotRoutesWrap");
    if (!sorted.length) {
      wrap.innerHTML = `<span class="text-xs muted">航线数据持续积累中</span>`;
      return;
    }
    wrap.innerHTML = sorted
      .map(
        (rt) => `<button class="pill mono" data-o="${esc(rt.origin)}" data-d="${esc(rt.dest)}" type="button">
          ${esc(rt.origin)}→${esc(rt.dest)} <span class="muted">${esc(apName(rt.origin).slice(0, 2))}-${esc(apName(rt.dest).slice(0, 2))} (${rt.flights.size}班)</span>
        </button>`
      )
      .join("");
    wrap.querySelectorAll("[data-o]").forEach((b) =>
      b.addEventListener("click", () => {
        document.getElementById("routeOrigin").value = b.dataset.o;
        document.getElementById("routeDest").value = b.dataset.d;
        renderRouteCompare();
      })
    );
    if (!document.getElementById("routeOrigin").value && sorted[0]) {
      document.getElementById("routeOrigin").value = sorted[0].origin;
      document.getElementById("routeDest").value = sorted[0].dest;
    }
  }

  const SAME_CITY_GROUPS = [
    ["PEK", "PKX"],
    ["SHA", "PVG"],
    ["CTU", "TFU"],
    ["HND", "NRT"],
    ["LHR", "LGW"],
  ];

  function expandCityAirports(code, enabled) {
    if (!enabled) return [code];
    for (const grp of SAME_CITY_GROUPS) {
      if (grp.includes(code)) return grp;
    }
    return [code];
  }

  function renderRouteCompare() {
    const meta = flightMeta();
    if (!meta || (!state.bundle && !document.getElementById("routeOrigin").value)) {
      document.getElementById("routeResultArea").textContent = "正在同步航线，完成后将自动对比";
      return;
    }
    const ori = document.getElementById("routeOrigin").value.trim().toUpperCase();
    const dst = document.getElementById("routeDest").value.trim().toUpperCase();
    const bidir = document.getElementById("routeBidir").checked;
    const sameCity = document.getElementById("routeSameCity")?.checked ?? true;
    if (ori.length !== 3 || dst.length !== 3) return toast("请输入 3 位机场三字码（如 CKG、PEK）");

    const oriSet = new Set(expandCityAirports(ori, sameCity));
    const dstSet = new Set(expandCityAirports(dst, sameCity));

    const start = AeroView.dayAt(-29), end = AeroView.dayAt(0);
    const matches = (from, to) =>
      (oriSet.has(from) && dstSet.has(to)) || (bidir && dstSet.has(from) && oriSet.has(to));
    const matched = state.bundle ? state.records.select((fn, from, to) => matches(from, to), start, end) : [];
    const area = document.getElementById("routeResultArea");
    const pending = AeroView.routeMovements(meta.awaiting_aircraft, 30, matches);
    function showArrivals() {
      AeroView.routeArrivals(area, pending, !matched.length, (fn, leg) => {
        document.getElementById("flightDays").value = "30";
        switchTab("flight");
        renderFlight(fn, true, leg);
      }, meta.airline_icao, meta.cz_context);
    }
    if (!state.bundle) {
      area.textContent = "正在同步机型记录，完成后将自动对比";
      return showArrivals();
    }
    if (!matched.length && pending.length) {
      area.replaceChildren();
      return showArrivals();
    }
    if (!matched.length) {
      area.innerHTML = `<div class="card empty-box">近 30 天云端暂未捕获 ${esc([...oriSet].join("/"))} ${bidir ? "⇄" : "→"} ${esc([...dstSet].join("/"))} 的匹配记录，可点击上方热门航线查看。</div>`;
      return;
    }

    const legs = new Map();
    for (const row of matched) {
      const key = row.flight_no+"|"+AeroView.legKey(row);
      if (!legs.has(key)) legs.set(key, []);
      legs.get(key).push(row);
    }
    const list = [...legs.values()]
      .map(group => analyzeFlightLocal(group[0].flight_no, 30, null, group))
      .filter(x => x.found)
      .sort((a,b) => (b.recommend ?? 0)-(a.recommend ?? 0) || (b.wbRate ?? -1)-(a.wbRate ?? -1) || b.total-a.total
        || a.flight_no.localeCompare(b.flight_no) || a.origin.localeCompare(b.origin) || a.dest.localeCompare(b.dest));
    const oriLabel = oriSet.size > 1 ? [...oriSet].join("/") : `${apName(ori)}(${ori})`;
    const dstLabel = dstSet.size > 1 ? [...dstSet].join("/") : `${apName(dst)}(${dst})`;

    area.innerHTML = `
      <div class="card">
        <div class="card-head">
          <h3><ap-icon name="chart"></ap-icon> ${esc(oriLabel)} ${bidir ? "⇄" : "→"} ${esc(dstLabel)}</h3>
          <span class="badge badge-info">共 ${list.length} 个航班</span>
        </div>
        <div id="mChartRoute" class="chart-box"></div>
      </div>

      <div class="card mt-12">
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>航班</th><th>航司</th><th>方向</th><th>主力机型</th><th>宽体率</th><th>稳定度</th><th>样本</th></tr>
            </thead>
            <tbody>
              ${list
                .map(
                  (f) => `
                <tr>
                  <td><button class="link-btn mono" data-origin="${esc(f.origin)}" data-dest="${esc(f.dest)}" data-jump-fn="${esc(f.flight_no)}">${esc(f.flight_no)}</button></td>
                  <td>${esc(f.airline_name)}</td>
                  <td class="mono">${esc(f.origin)}→${esc(f.dest)}</td>
                  <td class="mono"><strong>${esc(f.dominant.short)}</strong></td>
                  <td class="mono" style="color:${f.wbRate >= 70 ? "var(--emerald)" : "var(--text)"}"><strong>${f.wbRate == null ? "—" : f.wbRate+"%"}</strong></td>
                  <td>${f.score == null ? esc(f.gradeLabel) : f.score+" 分"}</td>
                  <td class="mono">${f.total} 班</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    area.querySelectorAll("[data-jump-fn]").forEach((b) =>
      b.addEventListener("click", () => {
        switchTab("flight");
        renderFlight(b.dataset.jumpFn, true, {origin:b.dataset.origin, destination:b.dataset.dest});
      })
    );

    const rows = list.map(f => [f.flight_no, f.dominant.short, f.wbRate, f.score, f.origin+" → "+f.dest]);
    showArrivals();
    const decorate = AeroLibrary.addFlightLogos(area, list, state.bundle.airline_icao);
    mountChart("mChartRoute", (t, chart) => window.routeRankingOption(chart, t, rows, decorate));
  }

  // ==================== Tab 3: Aircraft & Liveries ====================
  function renderRecentRegs() {
    const samples = new Map(), wide = new Set();
    state.records.forEach((fn, o, d, ac, reg, airline, wb) => {
      if (!reg) return;
      if (wb && wide.size < 16) wide.add(reg);
      if (!state.bundle.aircraft_ref[ac]?.regional) return;
      const prev = samples.get(ac);
      if (!prev || (!prev.startsWith("B-") && reg.startsWith("B-"))) {
        samples.set(ac, reg);
      }
    }, true);
    const regional = [...samples].sort((a,b) => Number(b[1].startsWith("B-")) - Number(a[1].startsWith("B-"))).slice(0, 6);
    const regs = [...new Set([...regional.map(([,reg]) => reg), ...wide])].slice(0, 16);
    const wrap = document.getElementById("recentRegsWrap");
    wrap.innerHTML = regs
      .map((reg) => {
        const code = regional.find(([,r]) => r === reg)?.[0];
        return `<button class="pill mono" data-reg="${esc(reg)}" type="button">${code ? esc(AeroLibrary.model(code)) + " · " : ""}${esc(reg)}</button>`;
      })
      .join("");
    wrap.querySelectorAll("[data-reg]").forEach((b) =>
      b.addEventListener("click", () => renderReg(b.dataset.reg))
    );
  }

  function renderLiveryGallery() {
    const fleet = Object.values(state.bundle.fleet || {}).filter((f) => f.is_special_livery);
    const gallery = document.getElementById("liveryGallery");
    gallery.innerHTML = fleet
      .map((f) => {
        const cnt = state.regCounts.get(f.registration) || 0;
        return `
          <div class="reg-tile special" data-reg="${esc(f.registration)}">
            <div class="reg-tile-top">
              <strong class="mono" style="color:var(--accent)">${esc(f.registration)}</strong>
              <span class="badge badge-info">${esc(f.aircraft_icao)}</span>
            </div>
            <div class="mt-6"><span class="badge badge-gold"><ap-icon name="paint"></ap-icon> ${esc(f.livery_name)}</span></div>
            <div class="text-xs mt-6"><strong>${esc(f.airline_name)}</strong> · ${esc(f.aircraft_name)}</div>
            <div class="text-xs muted mt-4">${esc(f.cabin_layout || "")}</div>
            <div class="text-xs muted mt-4">云端已捕获 ${cnt} 班</div>
          </div>`;
      })
      .join("");
    gallery.querySelectorAll("[data-reg]").forEach((el) =>
      el.addEventListener("click", () => {
        renderReg(el.dataset.reg);
        window.scrollTo({ top: 0, behavior: "smooth" });
      })
    );
  }

  function renderReg(rawReg, selectedType = "") {
    const reg = AeroLibrary.registration(rawReg);
    if (!reg) return;
    state.currentReg = reg;
    state.currentRegType = selectedType;
    document.getElementById("regInput").value = reg;
    if (!state.bundle) {
      const area = document.getElementById("regResultArea");
      area.textContent = "正在同步机号记录，完成后将自动显示";
      if (firstIndex) {
        const card = document.createElement("div");
        card.className = "card reg-identity";
        area.append(card);
        // A flight can open before the daily files and fleet index arrive.
        AeroLibrary.mountPhoto(card, reg, firstIndex.auth_api_base || "", "registration", selectedType);
      }
      return;
    }
    const fl = state.bundle.fleet?.[reg] || null;
    const alt = reg.startsWith("B-") ? reg.replace("-", "") : reg;
    const rows = state.records
      .select((fn, o, d, registration) => registration === reg || registration === alt)
      .sort((a, b) => b.flight_date.localeCompare(a.flight_date));
    const area = document.getElementById("regResultArea");

    const acCode = selectedType || fl?.aircraft_icao || rows[0]?.actual_aircraft || "";
    area.innerHTML = `
      <div class="card">
        <div class="reg-identity">
        <div class="hero-route">
          <div>
            <span class="flight-big mono">${esc(reg)}</span>
            ${acCode ? `<span class="badge badge-info" style="margin-left:6px;">${esc(AeroLibrary.model(acCode, reg, rows[0]?.flight_date))}</span>` : ""}
            ${fl?.is_special_livery ? `<span class="badge badge-gold" style="margin-left:4px;"><ap-icon name="paint"></ap-icon> ${esc(fl.livery_name)}</span>` : ""}
          </div>
          <span class="badge badge-real">云端捕获 ${rows.length} 班</span>
        </div>
        </div>

        ${fl ? `<div class="callout mt-10"><strong>${esc(fl.airline_name)}</strong> · ${esc(fl.cabin_layout || "")} · 机龄 ${fl.age_years ?? "未知"} 年 ${fl.has_wifi ? "· 📶 Wi-Fi" : ""}<div class="text-xs muted mt-4">${esc(fl.notes || "")}</div></div>` : ""}

        <div class="btn-row mt-10">
          <a class="ext-link" href="https://www.flightradar24.com/data/aircraft/${encodeURIComponent(reg.toLowerCase())}" target="_blank" rel="noopener">FR24 轨迹 ↗</a>
          <a class="ext-link" href="https://www.planespotters.net/search?q=${encodeURIComponent(reg)}" target="_blank" rel="noopener">Planespotters 档案 ↗</a>
        </div>

        ${
          rows.length
            ? `<div class="table-scroll mt-12">
                <table class="data-table">
                  <thead><tr><th>日期</th><th>航班</th><th>航线</th><th>机型</th></tr></thead>
                  <tbody>
                    ${rows
                      .map(
                        (r) => `
                      <tr>
                        <td class="mono">${esc(r.flight_date)}</td>
                        <td><button class="link-btn mono" data-origin="${esc(r.origin)}" data-dest="${esc(r.destination)}" data-jump-fn="${esc(r.flight_no)}">${esc(r.flight_no)}</button></td>
                        <td class="mono">${r.origin && r.destination ? esc(r.origin) + "→" + esc(r.destination) : "航段待核"}</td>
                        <td class="mono">${esc(AeroLibrary.model(r.actual_aircraft, r.registration, r.flight_date))}</td>
                      </tr>`
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>`
            : `<div class="text-sm muted mt-12">近 30 天云端暂未捕获到 ${esc(reg)} 在飞，可持续关注每日自动抓拍。</div>`
        }
      </div>
    `;
    if (fl || rows.length) AeroLibrary.mountPhoto(area.querySelector(".reg-identity"), reg, state.authApiBase, "registration",
      selectedType || rows[0]?.actual_aircraft || acCode);
    AeroLibrary.addFlightLogos(area, rows, state.bundle.airline_icao);
    area.querySelectorAll("[data-jump-fn]").forEach((b) =>
      b.addEventListener("click", () => {
        switchTab("flight");
        renderFlight(b.dataset.jumpFn, true, {origin:b.dataset.origin, destination:b.dataset.dest});
      })
    );
  }

  // ==================== Tab 4: Cloud Overview & Optional Browser-Local AI ====================
  // The checked index carries the collector's own status. Never promote a
  // partial download to a completed local history or an offline snapshot.
  function renderRadarStatus() {
    const cs = flightMeta()?.cloud_status;
    const bjt = new Date(Date.parse(cs?.last_run_bjt) + 8 * 3600000);
    const time = Number.isFinite(bjt.getTime())
      ? "最近采集 " + bjt.toISOString().slice(5, 16).replace("T", " ") + "（北京时间）"
      : "采集时间未知";
    document.getElementById("cloudRunTime").textContent =
      time + (state.bundle ? "" : " · 本机明细尚未同步完成");
    const western = document.getElementById("westernStatus");
    western.textContent = AeroLibrary.westernBrief(cs?.western_today);
    western.hidden = !western.textContent;
  }

  function renderCloudOverview() {
    if (!state.bundle) return;
    renderRadarStatus();
    document.getElementById("cloudCharts").hidden = false;
    const st = state.bundle.stats;
    const cs = state.bundle.cloud_status || {};
    document.getElementById("cloudKpiGrid").innerHTML = `
      <div class="kpi-box"><div class="kpi-label">大陆机场进出港 · ${esc(cs.today_date || "")}</div><div class="kpi-val mono">${cs.mainland_auto_today ?? "—"}</div><div class="kpi-sub">自动记录，含境内 ${cs.domestic_auto_today ?? "—"} 班</div></div>
      <div class="kpi-box"><div class="kpi-label">本轮自动补采</div><div class="kpi-val mono">${(cs.buffer_added ?? 0) + (cs.regional_recheck_added ?? 0)}</div><div class="kpi-sub">分区复扫 ${cs.regional_recheck_added ?? "—"} 班 · ${cs.buffer_samples_read ? "缓存补回 " + (cs.buffer_added ?? "—") + " 班" : "本轮无缓存观测"}</div></div>
      <div class="kpi-box"><div class="kpi-label">真实总记录</div><div class="kpi-val mono" style="color:var(--emerald)">${st.total_records}</div><div class="kpi-sub">近 ${st.days_stored} 天滚动</div></div>
      <div class="kpi-box"><div class="kpi-label">覆盖航班数</div><div class="kpi-val mono">${st.unique_flights}</div><div class="kpi-sub">已识别航线 ${st.unique_routes}</div></div>
      <div class="kpi-box"><div class="kpi-label">宽体机记录</div><div class="kpi-val mono" style="color:var(--accent)">${st.widebody_records}</div><div class="kpi-sub">独立注册号 ${st.unique_registrations}</div></div>
      <div class="kpi-box"><div class="kpi-label">保留窗口</div><div class="kpi-val mono">${state.bundle.retention_days} 天</div><div class="kpi-sub">超期自动清理</div></div>
    `;

    const cov = state.bundle.archive_coverage || {};
    const lines = [];
    const verified = state.bundle.movement_coverage;
    if (verified?.arrivals) {
      lines.push(`近 14 个完整自然日 · 航司动态抽查的 ${verified.arrivals} 个实际到达航段中，${verified.identified} 个已核实机型，${verified.arrivals - verified.identified} 个待核实。仅统计抽查样本。`);
    }
    if (cs.global_feed) {
      const world = cs.global_feed;
      lines.push(`海外航段补采 · 今日 ${Number(world.today || 0)} 条，覆盖 ${Number(world.routes_today || 0)} 个方向，其中支线机型 ${Number(world.regional_today || 0)} 条。本轮新增 ${Number(world.added || 0)} 条。`);
      if (world.error) lines.push("本轮海外航段匹配暂不可用，已保留之前的记录。");
    }
    if (cs.movement_feed) {
      const feeds = cs.movement_feed;
      const boards = [["airline_hna","海航系"],["airline_3u","川航"],["airline_tv","藏航"],
        ["airline_cz","南航"],["airport_ctu","成都双流"],["airport_hyn","台州路桥"],
        ["airport_syx","三亚凤凰"],["airport_hak","海口美兰"],
        ["airport_xmn","厦门高崎"], ["airport_hgh","杭州萧山"]].filter(([key]) => feeds[key]);
      if (boards.length) lines.push("本轮新增或核实的航段 · " + boards.map(([key,name]) =>
        `${name} ${Number(feeds[key].written || 0)} 条`).join(" · ") + "（含历史补采）。");
      const awaiting = boards.reduce((n, [key]) => n + Number(feeds[key].awaiting || 0), 0);
      if (awaiting) lines.push(`本轮另有 ${awaiting} 条航司实飞记录待核对机型，未计入机型统计。`);
      const paused = boards.filter(([key]) => feeds[key]?.error).map(([,name]) => name);
      if (paused.length) lines.push(paused.join("、") + " 暂时不可用，等待自动重试。");
    }
    if (cs.pending_route_observations) {
      lines.push(`今日另有 ${cs.pending_route_observations} 条观测的航段待核实，未计入机场对和航线排名。`);
    }
    lines.push(`桃园机场本轮补回 ${cs.tpe_added ?? "—"} 班（仅含大陆航点）。`);
    if (cov.day) {
      const label = cov.prior_report ? "归档复核（已排除待核航段）" : "归档补采";
      lines.push(`${cov.day} ${label} · 大陆境内 ${cov.before.domestic_auto_today} → ${cov.after.domestic_auto_today} 班`);
      if (cov.archive_segment || cov.archive_regional || cov.archive_global || cov.archive_international) {
        const segments = [["国内经停", cov.archive_segment], ["大陆进出境", cov.archive_international],
          ["海外支线", cov.archive_regional], ["海外其他航段", cov.archive_global]];
        lines.push("归档多点匹配 · " + segments.filter(([,n]) => n).map(([label,n]) =>
          label + " " + Number(n) + " 条").join("，") + "。仅核实空中飞行。");
      }
      if (cov.net_legs && Number.isFinite(cov.net_legs.total)) {
        lines.push(`本次归档可查航段净增 ${cov.net_legs.total} 条，其中西部互飞 ${cov.net_legs.western} 条，全球支线 ${cov.net_legs.regional} 条。两类可能重叠。`);
      }
      if (cov.hkg_total) {
        const pct = n => (100 * n / cov.hkg_total).toFixed(1) + "%";
        lines.push(`香港往返大陆客运覆盖 · ${cov.hkg_before}/${cov.hkg_total}（${pct(cov.hkg_before)}）→ ${cov.hkg_after}/${cov.hkg_total}（${pct(cov.hkg_after)}）`);
      }
      lines.push("境内重点航线 · 补采前后已识别班次（无实际总班次分母）");
      for (const [route, counts] of Object.entries(cov.routes)) lines.push(route + "　" + counts.join(" → "));
    }
    document.getElementById("archiveCoverage").innerHTML = lines.map(line => `<p class="mt-6">${esc(line)}</p>`).join("");
    const zoneNames = {
      global: "海外航段补采",
      cn_north: "华北",
      cn_northwest: "西北走廊",
      cn_central: "华中",
      cn_east: "华东",
      cn_south: "华南",
      cn_west: "西南成渝昆",
      cn_taiwan: "东南台北",
      cn_northeast: "东北",
      cn_farwest: "新疆",
      asia_hubs: "亚太枢纽",
      mideast_hubs: "中东",
      europe_hubs: "欧洲",
      americas_oceania: "欧美澳",
    };
    const zc = cs.zone_counts || {};
    const zKeys = Object.keys(zc);
    if (zKeys.length) {
      mountChart("chartZoneBars", (t) => ({
        backgroundColor: "transparent",
        title: { text: "最近一轮各区域实时捕获分布", textStyle: { color: t.text, fontSize: 13 }, left: 0 },
        tooltip: { trigger: "axis", backgroundColor: t.tipBg, borderColor: t.tipBorder, textStyle: { color: t.text } },
        grid: { top: 36, right: 12, bottom: 28, left: 40 },
        xAxis: { type: "category", data: zKeys.map((k) => zoneNames[k] || k), axisLabel: { color: t.text, fontSize: 11 } },
        yAxis: { type: "value", axisLabel: { color: t.muted }, splitLine: { lineStyle: { color: t.split, type: "dashed" } } },
        series: [{ type: "bar", barMaxWidth: 28, data: zKeys.map((k) => zc[k]), itemStyle: { color: "#38bdf8", borderRadius: [6, 6, 0, 0] } }],
      }));
    }

    const topAc = st.top_aircraft || [];
    if (topAc.length) {
      mountChart("chartTopAircraft", (t) => ({
        backgroundColor: "transparent",
        title: { text: "近 30 天高频执飞机型 TOP", textStyle: { color: t.text, fontSize: 13 }, left: 0 },
        tooltip: { trigger: "axis", backgroundColor: t.tipBg, borderColor: t.tipBorder, textStyle: { color: t.text } },
        grid: { top: 36, right: 12, bottom: 28, left: 40 },
        xAxis: { type: "category", data: topAc.map((x) => AeroLibrary.model(x.code)), axisLabel: { color: t.text, fontSize: 10 } },
        yAxis: { type: "value", axisLabel: { color: t.muted }, splitLine: { lineStyle: { color: t.split, type: "dashed" } } },
        series: [{ type: "bar", barMaxWidth: 26, data: topAc.map((x) => x.count), itemStyle: { color: "#10b981", borderRadius: [6, 6, 0, 0] } }],
      }));
    }
  }

  async function refreshMobileAuthUI() {
    const btn = document.getElementById("btnMobileAuth");
    const note = document.getElementById("mAuthModeNote");
    const loggedBox = document.getElementById("mAuthLoggedIn");
    const formBox = document.getElementById("mAuthForm");

    if (note) {
      note.innerHTML = state.authApiBase
        ? `☁️ <strong>云端账号服务已连接</strong>：登录后，本机收藏和查询历史会合并到该账号，跨设备同步，API Key 加密共享。`
        : `⚠️ 尚未部署 Cloudflare Worker（<code>cloud_data/auth_config.json</code> 中未填地址）。部署完成后手机与电脑即可跨端登录共享 API Key；目前仍可在「☁️ 云端概览」填写手机本机 Key。`;
    }

    if (state.authApiBase && state.authToken) {
      try {
        const token = state.authToken;
        const r = await fetch(`${state.authApiBase}/api/auth/me`, {
          signal:AbortSignal.timeout(12000),
          headers: { Authorization: `Bearer ${state.authToken}` },
        });
        const j = await r.json();
        if (token !== state.authToken) return;
        if (r.ok && j.ok) {
          state.authUser = j.user.username;
          state.cloudVault = j.vault;
          localStorage.setItem("aeropattern_cloud_user", state.authUser);
          AeroSync.connect(j.user.id, token, state.authApiBase);
        } else if (r.status === 401) {
          AeroSync.disconnect();
          state.cloudVault = null;
          state.authToken = "";
          state.authUser = "";
          localStorage.removeItem("aeropattern_cloud_token");
          localStorage.removeItem("aeropattern_cloud_user");
        }
      } catch {
        // Retry authentication when connectivity returns.
      }
    }

    if (state.authToken && state.authUser) {
      if (btn) btn.title = `已登录：${state.authUser}`;
      document.getElementById("mAuthUserLabel").textContent = state.authUser;
      loggedBox.style.display = "block";
      formBox.style.display = "none";
    } else {
      if (btn) btn.title = "登录同步收藏、历史和 API Key";
      loggedBox.style.display = "none";
      formBox.style.display = "block";
    }
    loadMobileAiUI();
  }

  function loadMobileAiUI() {
    if (state.authApiBase && state.authToken && state.cloudVault) {
      const prov = state.cloudVault.active_provider || "deepseek";
      document.getElementById("mobileAiProvider").value = prov;
      document.getElementById("mobileAiKey").value = "";
      const pInfo = state.cloudVault.providers?.[prov];
      document.getElementById("mobileAiStatus").textContent = pInfo?.has_key
        ? `☁️ 已登录账号 ${state.authUser} · 共享 ${prov} Key (${pInfo.api_key_masked})，修改后自动同步至电脑端`
        : `☁️ 已登录账号 ${state.authUser} · 当前模型暂未保存 Key，填入保存后将自动共享给电脑端`;
      return;
    }
    const prov = localStorage.getItem("aeropattern_mobile_ai_provider") || "deepseek";
    const key = localStorage.getItem("aeropattern_mobile_ai_key") || "";
    document.getElementById("mobileAiProvider").value = prov;
    document.getElementById("mobileAiKey").value = "";
    document.getElementById("mobileAiStatus").textContent = key
      ? `✅ 本机已保存 ${prov} API Key（尾号 ****${key.slice(-4)}），仅存本机浏览器`
      : "当前未配置手机端 Key（不影响免费查看所有图表与规则结论）";
  }

  async function runMobileAiForFlight(d) {
    const out = document.getElementById("mobileAiOut");
    const btn = document.getElementById("btnMobileAiFlight");
    const prompt = `你是专业民航飞友顾问。有效日期少于 7 天或无稳定度评分时，只描述已采集记录，不评级、不预测。未采集不代表停飞。请仅根据以下真实统计数据，用简洁中文 Markdown 输出 ${d.flight_no} (${d.origin || "?"}->${d.dest || "?"}) 的执飞规律研判（包含主力机型、宽体率、周期规律和购票建议，不要编造数据）：\n${JSON.stringify({
      flight_no: d.flight_no,
      total_flights: d.total, sample_days:d.sample, stability_score:d.score, stability_label:d.gradeLabel,
      dominant: d.dominant,
      widebody_rate: d.wbRate,
      distribution: d.dist,
      weekday_matrix: d.wdMatrix,
      registrations: d.regs.slice(0, 6),
    })}`;

    // Mode A: Use shared Cloud Account Encrypted Vault Proxy (0 CORS issues!)
    if (state.authApiBase && state.authToken) {
      btn.disabled = true;
      btn.textContent = "⏳ 云端账号 AI 分析中...";
      out.innerHTML = `<div class="muted text-sm">正在通过账号共享加密密钥调用大模型分析 ${esc(d.flight_no)}...</div>`;
      try {
        const resp = await fetch(`${state.authApiBase}/api/ai/proxy`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${state.authToken}`,
          },
          body: JSON.stringify({ messages: [{ role: "user", content: prompt }] }),
        });
        const j = await resp.json();
        if (!resp.ok || !j.ok) throw new Error(j.error || `HTTP ${resp.status}`);
        out.innerHTML = `<div class="text-xs muted mb-4"><ap-icon name="cloud"></ap-icon> 账号共享模型：${esc(j.provider)} (${esc(j.model)}) · ${j.latency_ms} ms</div>` + renderMd(j.content);
      } catch (err) {
        out.innerHTML = `<div class="callout gold">调用失败：${esc(err.message)}</div>`;
      } finally {
        btn.disabled = false;
        btn.innerHTML = "<ap-icon name='dots'></ap-icon> AI 深度研判";
      }
      return;
    }

    // Mode B: Fallback to browser-local key
    const prov = localStorage.getItem("aeropattern_mobile_ai_provider") || "deepseek";
    const key = localStorage.getItem("aeropattern_mobile_ai_key") || "";
    if (!key) {
      toast("请先点击右上角 👤 登录共享账号，或在「☁️ 云端概览」填入 API Key");
      switchTab("cloud");
      return;
    }
    btn.disabled = true;
    btn.textContent = "⏳ AI 分析中...";
    out.innerHTML = `<div class="muted text-sm">正在直连 ${esc(prov)} 分析 ${esc(d.flight_no)}...</div>`;

    try {
      let text = "";
      if (prov === "gemini") {
        const resp = await fetch(
          `https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash:generateContent?key=${encodeURIComponent(key)}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ contents: [{ role: "user", parts: [{ text: prompt }] }] }),
          }
        );
        const json = await resp.json();
        if (!resp.ok) throw new Error(json.error?.message || `HTTP ${resp.status}`);
        text = json.candidates?.[0]?.content?.parts?.map((p) => p.text || "").join("") || "";
      } else {
        const endpoint =
          prov === "qwen"
            ? "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
            : "https://api.deepseek.com/v1/chat/completions";
        const model = prov === "qwen" ? "qwen-plus" : "deepseek-chat";
        const resp = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
          body: JSON.stringify({ model, messages: [{ role: "user", content: prompt }], temperature: 0.4 }),
        });
        const json = await resp.json();
        if (!resp.ok) throw new Error(json.error?.message || `HTTP ${resp.status}`);
        text = json.choices?.[0]?.message?.content || "";
      }
      out.innerHTML = renderMd(text || "模型返回为空");
    } catch (err) {
      out.innerHTML = `<div class="callout gold">调用失败：${esc(err.message)}（提示：登录 Cloudflare 云端账号后可自动转发解决跨域限制）</div>`;
    } finally {
      btn.disabled = false;
      btn.innerHTML = "<ap-icon name='dots'></ap-icon> AI 深度研判";
    }
  }

  // ==================== Navigation & Init ====================
  function switchTab(tab, registration, selectedType = "") {
    state.activeTab = tab;
    if (tab === "liveries") AeroLibrary.open();
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${tab}`));
    if (tab === "aircraft" && (registration || state.bundle)) {
      renderReg(registration || state.currentReg || "B-2002", selectedType);
    }
    if (tab === "route") renderRouteCompare();
    if (!state.bundle) return;
    if (tab === "cloud") renderCloudOverview();
    setTimeout(resizeCharts, 40);
  }

  function init() {
    AeroLibrary.init((fn, leg) => renderFlight(fn, true, leg), (reg, type) => {
      switchTab("aircraft", reg, type);
      window.scrollTo(0, 0);
    }, toast);
    document.getElementById("openArchive").onclick = () => {
      switchTab("liveries");
      window.scrollTo(0, 0);
    };
    applyTheme(localStorage.getItem("aeropattern_pages_theme") || "dark");
    loadMobileAiUI();

    document.getElementById("brandHome").addEventListener("click", () => switchTab("flight"));
    document.getElementById("btnThemeToggle").addEventListener("click", () =>
      applyTheme(getTheme() === "dark" ? "light" : "dark")
    );
    document.getElementById("btnReloadBundle").addEventListener("click", async () => {
      toast("正在刷新云端最新快照...");
      if (await loadBundle()) toast("已核对最新云端数据");
      else toast("刷新失败，请检查网络后重试");
    });

    document.querySelectorAll(".nav-item").forEach((b) =>
      b.addEventListener("click", () => switchTab(b.dataset.tab))
    );

    document.getElementById("btnSearchFlight").addEventListener("click", () =>
      renderFlight(document.getElementById("flightInput").value, true)
    );
    document.getElementById("flightInput").addEventListener("input", () => { editingFlight = true; });
    document.getElementById("flightInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") renderFlight(e.target.value, true);
    });
    document.getElementById("flightDays").addEventListener("change", () => {
      if (state.currentFlight) renderFlight(state.currentFlight);
    });
    document.getElementById("btnCompareRoute").addEventListener("click", renderRouteCompare);
    document.getElementById("btnSwapRoute").addEventListener("click", () => {
      const o = document.getElementById("routeOrigin");
      const d = document.getElementById("routeDest");
      [o.value, d.value] = [d.value, o.value];
      renderRouteCompare();
    });
    document.getElementById("routeBidir").addEventListener("change", renderRouteCompare);
    document.getElementById("routeSameCity")?.addEventListener("change", renderRouteCompare);

    document.getElementById("btnSearchReg").addEventListener("click", () =>
      renderReg(document.getElementById("regInput").value)
    );
    document.getElementById("regInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") renderReg(e.target.value);
    });

    // Mobile Auth Modal bindings
    let mAuthMode = "login";
    const openMAuth = () => {
      document.getElementById("mAuthErr").style.display = "none";
      document.getElementById("mAuthBackdrop").style.display = "grid";
    };
    const closeMAuth = () => (document.getElementById("mAuthBackdrop").style.display = "none");
    document.getElementById("btnMobileAuth").addEventListener("click", openMAuth);
    document.getElementById("btnCloseMAuth").addEventListener("click", closeMAuth);
    document.getElementById("mAuthBackdrop").addEventListener("click", (e) => {
      if (e.target.id === "mAuthBackdrop") closeMAuth();
    });
    document.querySelectorAll("[data-mauth-mode]").forEach((b) =>
      b.addEventListener("click", () => {
        mAuthMode = b.dataset.mauthMode;
        document.querySelectorAll("[data-mauth-mode]").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        document.getElementById("btnMAuthSubmit").textContent = mAuthMode === "register" ? "注册并登录" : "登录";
        document.getElementById("mAuthPwRules").style.display = mAuthMode === "register" ? "block" : "none";
        document.getElementById("mAuthErr").style.display = "none";
      })
    );
    document.getElementById("mAuthPassword").addEventListener("input", (e) => {
      const pw = e.target.value || "";
      const mark = (id, ok, t) => {
        const el = document.getElementById(id);
        el.style.color = ok ? "var(--emerald)" : "";
        el.textContent = (ok ? "✓ " : "○ ") + t;
      };
      mark("mRuleLen", pw.length >= 8 && pw.length <= 15, "8–15位");
      mark("mRuleAlpha", /[A-Za-z]/.test(pw), "含字母");
      mark("mRuleDigit", /\d/.test(pw), "含数字");
    });
    document.getElementById("btnMAuthSubmit").addEventListener("click", async () => {
      const errEl = document.getElementById("mAuthErr");
      errEl.style.display = "none";
      if (!state.authApiBase) {
        errEl.textContent = "云端账号服务尚未部署（请先完成 Cloudflare Worker 一键部署并填入 auth_config.json）";
        errEl.style.display = "block";
        return;
      }
      const username = document.getElementById("mAuthUsername").value.trim();
      const password = document.getElementById("mAuthPassword").value;
      if (mAuthMode === "register" && !/^(?=.*[A-Za-z])(?=.*\d).{8,15}$/.test(password)) {
        errEl.textContent = "密码必须为 8–15 位，且至少包含 1 个英文字母和 1 个数字";
        errEl.style.display = "block";
        return;
      }
      try {
        const r = await fetch(`${state.authApiBase}/api/auth/${mAuthMode}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password }),
        });
        const j = await r.json();
        if (!r.ok || !j.ok) {
          errEl.textContent = j.error || "操作失败";
          errEl.style.display = "block";
          return;
        }
        state.authToken = j.token;
        state.authUser = j.user.username;
        state.cloudVault = j.vault;
        localStorage.setItem("aeropattern_cloud_token", state.authToken);
        localStorage.setItem("aeropattern_cloud_user", state.authUser);
        AeroSync.connect(j.user.id, j.token, state.authApiBase);
        document.getElementById("mAuthPassword").value = "";
        await refreshMobileAuthUI();
        closeMAuth();
        toast(`欢迎 ${state.authUser}！已同步账号共享 API Key`);
      } catch (err) {
        errEl.textContent = `连接失败：${err.message}`;
        errEl.style.display = "block";
      }
    });
    window.addEventListener("aero-session-expired", () => {
      document.getElementById("btnMAuthLogout").click();
      toast("登录已过期，请重新登录以继续同步");
    });
    window.addEventListener("online", () => { if (state.authToken) refreshMobileAuthUI(); });
    document.getElementById("btnMAuthLogout").addEventListener("click", () => {
      AeroSync.disconnect();
      state.authToken = "";
      state.authUser = "";
      state.cloudVault = null;
      localStorage.removeItem("aeropattern_cloud_token");
      localStorage.removeItem("aeropattern_cloud_user");
      refreshMobileAuthUI();
      toast("已退出登录");
    });

    document.getElementById("btnSaveMobileAi").addEventListener("click", async () => {
      const prov = document.getElementById("mobileAiProvider").value;
      const key = document.getElementById("mobileAiKey").value.trim();
      if (state.authApiBase && state.authToken) {
        try {
          const r = await fetch(`${state.authApiBase}/api/vault`, {
            method: "PUT",
            headers: {
              "Content-Type": "application/json",
              Authorization: `Bearer ${state.authToken}`,
            },
            body: JSON.stringify({ active_provider: prov, providers: { [prov]: { api_key: key } } }),
          });
          const j = await r.json();
          if (!r.ok || !j.ok) throw new Error(j.error || "保存失败");
          state.cloudVault = j.vault;
          loadMobileAiUI();
          toast("已加密保存至云端账号，电脑端登录即可共享！");
        } catch (err) {
          toast(`云端保存失败：${err.message}`);
        }
        return;
      }
      localStorage.setItem("aeropattern_mobile_ai_provider", prov);
      if (key) localStorage.setItem("aeropattern_mobile_ai_key", key);
      loadMobileAiUI();
      toast("已安全保存到本机浏览器");
    });
    document.getElementById("btnClearMobileAi").addEventListener("click", async () => {
      const prov = document.getElementById("mobileAiProvider").value;
      if (state.authApiBase && state.authToken) {
        await fetch(`${state.authApiBase}/api/vault`, {
          method: "PUT",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.authToken}` },
          body: JSON.stringify({ providers: { [prov]: { clear_key: true } } }),
        });
        await refreshMobileAuthUI();
        toast(`已清除云端账号中的 ${prov} Key`);
        return;
      }
      localStorage.removeItem("aeropattern_mobile_ai_key");
      loadMobileAiUI();
      toast("已清除本机保存的 Key");
    });

    loadBundle(true);
    setInterval(checkUpdates, 60000);
    setInterval(() => {
      if (state.authToken && !AeroSync.connected && navigator.onLine && !document.hidden) refreshMobileAuthUI();
    }, 120000);
    window.addEventListener("online", checkUpdates);
    window.addEventListener("focus", checkUpdates);
    window.addEventListener("offline", () => cacheStatus(true));
    window.addEventListener("pageshow", e => { if (e.persisted) checkUpdates(); });
    document.addEventListener("visibilitychange", checkUpdates);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
