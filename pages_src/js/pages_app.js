/* AeroPattern 0-Cost Mobile Online Edition (Pure Client-Side Analytics on GitHub Pages) */
(() => {
  const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
  const CN_AIRLINES = new Set([
    "CA", "MU", "CZ", "HU", "3U", "ZH", "MF", "HO", "FM", "SC", "EU", "9C",
    "GS", "JD", "PN", "KN", "GJ", "KY", "TV", "CX", "HX", "UO", "NX", "BR", "CI", "JX", "LD", "O3",
  ]);
  const PALETTE = ["#38bdf8", "#10b981", "#f59e0b", "#a78bfa", "#fb7185", "#2dd4bf", "#60a5fa", "#f97316"];

  const state = {
    bundle: null,
    records: [], // decoded objects
    flightFilter: "all",
    activeTab: "flight",
    currentFlight: "",
    currentReg: "",
    charts: new Map(), // id -> { inst, render }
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
    document.getElementById("btnThemeToggle").textContent = mode === "dark" ? "☀️" : "🌙";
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

  function mountChart(id, buildOpt) {
    const dom = document.getElementById(id);
    if (!dom || typeof echarts === "undefined") return;
    let entry = state.charts.get(id);
    if (entry && entry.inst.getDom() !== dom) {
      entry.inst.dispose();
      entry = null;
    }
    const inst = entry ? entry.inst : echarts.init(dom);
    const render = () => {
      inst.setOption(buildOpt(chartTokens()), true);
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
    for (const { inst } of state.charts.values()) {
      try { inst.resize(); } catch {}
    }
  }
  window.addEventListener("resize", resizeCharts);

  function weekdayIndex(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    const jsDay = new Date(y, m - 1, d).getDay(); // 0=Sun..6=Sat
    return (jsDay + 6) % 7; // 0=Mon..6=Sun
  }

  function acInfo(code) {
    const ref = state.bundle?.aircraft_ref?.[code];
    if (ref) return { code, ...ref };
    const wb = /^(A33|A34|A35|A38|B74|B76|B77|B78)/.test(code || "");
    return { code: code || "?", name: code || "未知", short: code || "未知", is_widebody: wb };
  }

  function apName(code) {
    return state.bundle?.airports?.[code]?.name || code || "-";
  }

  function airlineName(code) {
    return state.bundle?.airlines?.[code] || code || "未知航司";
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
  async function loadBundle() {
    try {
      const resp = await fetch(`./data/bundle.json?t=${Date.now()}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.bundle = data;
      // Decode compact tuple: [fn, date, ori, dst, ac, reg, airline, is_wb]
      state.records = (data.records || []).map((t) => ({
        flight_no: t[0],
        flight_date: t[1],
        origin: t[2],
        destination: t[3],
        actual_aircraft: t[4],
        registration: t[5],
        airline_iata: t[6],
        is_widebody: Boolean(t[7]),
      }));

      const cs = data.cloud_status || {};
      const ts = (cs.last_run_bjt || data.generated_at_bjt || "").replace("T", " ").slice(5, 16);
      document.getElementById("cloudFreshnessText").textContent =
        `云端更新 ${ts} · 真实 ${data.stats.total_records} 条 (${data.stats.days_stored} 天)`;

      populateDatalists();
      renderHotFlights();
      renderHotRoutes();
      renderLiveryGallery();
      renderRecentRegs();
      renderCloudOverview();

      const firstFlight = getFilteredFlights()[0]?.flight_no || state.records[0]?.flight_no;
      if (firstFlight) renderFlight(firstFlight);
      else document.getElementById("flightResultArea").innerHTML = `<div class="card empty-box">云端尚在首次积累数据，稍后刷新查看。</div>`;
    } catch (err) {
      document.getElementById("flightResultArea").innerHTML =
        `<div class="card empty-box">加载云端数据失败：${esc(err.message)}</div>`;
    }
  }

  function populateDatalists() {
    const flights = [...new Set(state.records.map((r) => r.flight_no))].sort();
    document.getElementById("flightDatalist").innerHTML = flights.slice(0, 600).map((f) => `<option value="${esc(f)}">`).join("");

    const regs = [...new Set([...Object.keys(state.bundle.fleet || {}), ...state.records.map((r) => r.registration).filter(Boolean)])].sort();
    document.getElementById("regDatalist").innerHTML = regs.slice(0, 600).map((r) => `<option value="${esc(r)}">`).join("");

    const aps = Object.entries(state.bundle.airports || {});
    document.getElementById("airportDatalist").innerHTML = aps
      .map(([c, info]) => `<option value="${esc(c)}">${esc(info.name)} (${esc(info.city)})</option>`)
      .join("");
  }

  // ==================== Tab 1: Flight Analysis ====================
  function getFilteredFlights() {
    const map = new Map();
    for (const r of state.records) {
      let item = map.get(r.flight_no);
      if (!item) {
        item = {
          flight_no: r.flight_no,
          airline: r.airline_iata,
          origin: r.origin,
          destination: r.destination,
          count: 0,
          wb: 0,
          latestAc: r.actual_aircraft,
        };
        map.set(r.flight_no, item);
      }
      item.count++;
      if (r.is_widebody) item.wb++;
      if (!item.origin && r.origin) { item.origin = r.origin; item.destination = r.destination; }
    }
    let arr = [...map.values()];
    if (state.flightFilter === "cn") arr = arr.filter((x) => CN_AIRLINES.has(x.airline));
    if (state.flightFilter === "widebody") arr = arr.filter((x) => x.wb > 0);
    if (state.flightFilter === "with_route") arr = arr.filter((x) => x.origin && x.destination);

    arr.sort((a, b) => {
      const aScore = (a.origin ? 20 : 0) + (CN_AIRLINES.has(a.airline) ? 10 : 0) + (a.wb > 0 ? 8 : 0) + a.count * 5;
      const bScore = (b.origin ? 20 : 0) + (CN_AIRLINES.has(b.airline) ? 10 : 0) + (b.wb > 0 ? 8 : 0) + b.count * 5;
      return bScore - aScore || a.flight_no.localeCompare(b.flight_no);
    });
    return arr;
  }

  function renderHotFlights() {
    const arr = getFilteredFlights().slice(0, 24);
    const wrap = document.getElementById("hotFlightsWrap");
    if (!arr.length) {
      wrap.innerHTML = `<span class="text-xs muted">该筛选下暂无记录</span>`;
      return;
    }
    wrap.innerHTML = arr
      .map((f) => {
        const wbPct = Math.round((f.wb * 100) / f.count);
        const rt = f.origin && f.destination ? ` ${f.origin}-${f.destination}` : "";
        return `<button class="pill mono" data-fn="${esc(f.flight_no)}" type="button">
          <strong>${esc(f.flight_no)}</strong><span class="muted">${esc(rt)}</span>
          ${wbPct >= 50 ? ` <span style="color:var(--emerald)">${esc(f.latestAc)}</span>` : ""}
        </button>`;
      })
      .join("");
    wrap.querySelectorAll("[data-fn]").forEach((b) =>
      b.addEventListener("click", () => renderFlight(b.dataset.fn))
    );
  }

  function analyzeFlightLocal(flightNo, days) {
    const fn = (flightNo || "").trim().toUpperCase().replace(/\s+/g, "");
    const today = new Date();
    const cutoff = new Date(today.getTime() - days * 86400000).toISOString().slice(0, 10);
    const rows = state.records
      .filter((r) => r.flight_no === fn && r.flight_date >= cutoff)
      .sort((a, b) => b.flight_date.localeCompare(a.flight_date));

    if (!rows.length) return { found: false, flight_no: fn };

    const total = rows.length;
    const acCounts = new Map();
    const regCounts = new Map();
    const wdMatrix = WEEKDAYS.map((label, i) => ({ weekday: i, label, total: 0, counts: {} }));
    let wbCount = 0;

    for (const r of rows) {
      acCounts.set(r.actual_aircraft, (acCounts.get(r.actual_aircraft) || 0) + 1);
      if (r.registration) regCounts.set(r.registration, (regCounts.get(r.registration) || 0) + 1);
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
        pct: Math.round((count * 1000) / total) / 10,
      }));
    const dominant = dist[0];
    const wbRate = Math.round((wbCount * 1000) / total) / 10;

    let streakDays = 0;
    const streakAc = rows[0].actual_aircraft;
    for (const r of rows) {
      if (r.actual_aircraft === streakAc) streakDays++;
      else break;
    }

    const score = Math.min(100, Math.round(dominant.pct * 0.88 + Math.min(12, total * 1.5)));
    const grade = score >= 88 ? ["S", "极稳"] : score >= 74 ? ["A", "较稳"] : score >= 55 ? ["B", "偶有串飞"] : ["C", "波动较高"];

    const origin = rows.find((r) => r.origin)?.origin || "";
    const dest = rows.find((r) => r.destination)?.destination || "";
    const regs = [...regCounts.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([reg, count]) => ({
        reg,
        count,
        fleet: state.bundle.fleet?.[reg] || null,
        ac: rows.find((r) => r.registration === reg)?.actual_aircraft || "",
      }));

    const liveries = regs.filter((x) => x.fleet?.is_special_livery);
    const verdict = `近 ${days} 天云端共捕获 ${fn} 真实执飞 ${total} 班：主力机型 ${dominant.name} (${dominant.code}，占 ${dominant.pct}%)，宽体率 ${wbRate}%，当前连续 ${streakDays} 班由 ${streakAc} 执飞${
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
      grade: grade[0],
      gradeLabel: grade[1],
      dist,
      topCodes: dist.slice(0, 6).map((d) => d.code),
      wdMatrix,
      regs,
      liveries,
      verdict,
      rows,
    };
  }

  function renderFlight(flightNo) {
    const fn = (flightNo || "").trim().toUpperCase();
    if (!fn) return;
    state.currentFlight = fn;
    document.getElementById("flightInput").value = fn;
    const days = Number(document.getElementById("flightDays").value || 30);
    const d = analyzeFlightLocal(fn, days);
    const area = document.getElementById("flightResultArea");

    if (!d.found) {
      area.innerHTML = `
        <div class="card empty-box">
          <h3>云端近 ${days} 天暂未捕获 ${esc(fn)}</h3>
          <p class="text-sm">可能该航班在云端每 2 小时扫频时点未处于空中，或暂未覆盖该区域接收站。可点击上方热门标签，或去外部雷达查看：</p>
          <div class="btn-row" style="justify-content:center; margin-top:10px;">
            <a class="ext-link" href="https://www.flightradar24.com/data/flights/${encodeURIComponent(fn.toLowerCase())}" target="_blank" rel="noopener">🌐 FR24 查 ${esc(fn)}</a>
            <a class="ext-link" href="https://www.flightera.net/en/flight/${encodeURIComponent(fn)}" target="_blank" rel="noopener">📊 Flightera 历史</a>
          </div>
        </div>`;
      return;
    }

    const rtText = d.origin && d.dest ? `${d.origin} ${apName(d.origin)} → ${d.dest} ${apName(d.dest)}` : "航线待补充";
    area.innerHTML = `
      <div class="card">
        <div class="hero-route">
          <div>
            <span class="flight-big mono">${esc(d.flight_no)}</span>
            <span class="badge" style="margin-left:6px;">${esc(d.airline_name)}</span>
          </div>
          <span class="badge badge-real">100% 真实云端捕获</span>
        </div>
        <div class="route-big mt-6">${esc(rtText)}</div>
        <div class="btn-row mt-8">
          <a class="ext-link" href="https://www.flightradar24.com/data/flights/${encodeURIComponent(d.flight_no.toLowerCase())}" target="_blank" rel="noopener">FR24 详情 ↗</a>
          <a class="ext-link" href="https://www.flightera.net/en/flight/${encodeURIComponent(d.flight_no)}" target="_blank" rel="noopener">Flightera ↗</a>
        </div>

        <div class="kpi-grid mt-12">
          <div class="kpi-box">
            <div class="kpi-label">主力机型</div>
            <div class="kpi-val mono" style="color:var(--accent)">${esc(d.dominant.code)}</div>
            <div class="kpi-sub">${esc(d.dominant.short)} · 占 ${d.dominant.pct}%</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">宽体机率</div>
            <div class="kpi-val mono" style="color:${d.wbRate >= 70 ? "var(--emerald)" : "var(--text)"}">${d.wbRate}%</div>
            <div class="kpi-sub">${d.dominant.is_widebody ? "宽体主力" : "窄体主力"}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">稳定度</div>
            <div class="kpi-val mono">${d.score}</div>
            <div class="kpi-sub">${esc(d.grade)} 级 · ${esc(d.gradeLabel)}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">真实样本</div>
            <div class="kpi-val mono">${d.total} 班</div>
            <div class="kpi-sub">连续 ${d.streakDays} 班 ${esc(d.streakAc)}</div>
          </div>
        </div>

        ${d.liveries.length ? `<div class="callout gold mt-12">🎨 <strong>彩绘/明星机出没：</strong>${d.liveries.map((l) => `${esc(l.reg)} (${esc(l.fleet.livery_name)})`).join(" · ")}</div>` : ""}

        <div class="callout mt-12">${esc(d.verdict)}</div>

        <div class="btn-row mt-10">
          <button class="btn btn-accent btn-sm" id="btnMobileAiFlight" type="button">✨ AI 深度研判（使用本机 Key）</button>
        </div>
        <div id="mobileAiOut" class="md-box mt-10"></div>
      </div>

      <div class="charts-two mt-12">
        <div class="card">
          <div class="card-head">
            <h3>📅 星期执飞热力图</h3>
            <span class="text-xs muted">近 ${d.days} 天各星期几累计次数 · 每天仅 1 班</span>
          </div>
          <div id="mChartHeatmap" class="chart-box"></div>
        </div>
        <div class="card">
          <div class="card-head"><h3>🍩 机型占比分布</h3></div>
          <div id="mChartDonut" class="chart-box"></div>
        </div>
      </div>

      <div class="card mt-12">
        <div class="card-head">
          <h3>📈 每日执飞时间线</h3>
          <span class="text-xs muted">每日 1 班 · 高柱=宽体 / 低柱=窄体</span>
        </div>
        <div id="mChartTimeline" class="chart-box-sm"></div>
      </div>

      <div class="card mt-12">
        <div class="card-head"><h3>🛩️ 执飞机号与真实台账</h3></div>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>日期</th><th>星期</th><th>航线</th><th>机型</th><th>机号</th></tr>
            </thead>
            <tbody>
              ${d.rows
                .map(
                  (r) => `
                <tr>
                  <td class="mono">${esc(r.flight_date)}</td>
                  <td>${WEEKDAYS[weekdayIndex(r.flight_date)]}</td>
                  <td class="mono">${esc(r.origin || "-")}→${esc(r.destination || "-")}</td>
                  <td><strong class="mono">${esc(r.actual_aircraft)}</strong> ${r.is_widebody ? `<span class="badge badge-real">宽体</span>` : ""}</td>
                  <td>${r.registration ? `<button class="link-btn mono" data-jump-reg="${esc(r.registration)}">${esc(r.registration)}</button>` : "-"}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    area.querySelectorAll("[data-jump-reg]").forEach((b) =>
      b.addEventListener("click", () => {
        switchTab("aircraft");
        renderReg(b.dataset.jumpReg);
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
          const ac = d.topCodes[p.value[1]];
          const cnt = p.value[2];
          const pct = w.total ? Math.round((cnt * 100) / w.total) : 0;
          return `<strong>${w.label} · ${ac}</strong><br/>所有${w.label}累计 ${w.total} 班（每天仅1班）<br/>其中 ${ac} 执飞 <strong>${cnt} 次</strong> (${pct}%)`;
        },
      },
      grid: { top: 16, right: 12, bottom: 36, left: 56 },
      xAxis: { type: "category", data: WEEKDAYS, axisLabel: { color: t.text, fontSize: 11 }, axisLine: { lineStyle: { color: t.split } } },
      yAxis: { type: "category", data: d.topCodes, axisLabel: { color: t.text, fontWeight: 700, fontSize: 11 }, axisLine: { lineStyle: { color: t.split } } },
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
        data: d.dist.map((x, i) => ({ name: x.code, value: x.count, itemStyle: { color: PALETTE[i % PALETTE.length] } })),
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
          return r ? `<strong>${r.flight_date} (${WEEKDAYS[weekdayIndex(r.flight_date)]}) · 当日 1 班</strong><br/>机型：${r.actual_aircraft} ${r.is_widebody ? "(宽体)" : "(窄体)"}<br/>机号：${r.registration || "-"}` : "";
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
    for (const r of state.records) {
      if (!r.origin || !r.destination) continue;
      const key = `${r.origin}-${r.destination}`;
      let it = rtMap.get(key);
      if (!it) { it = { origin: r.origin, dest: r.destination, flights: new Set(), count: 0, wb: 0 }; rtMap.set(key, it); }
      it.flights.add(r.flight_no);
      it.count++;
      if (r.is_widebody) it.wb++;
    }
    const sorted = [...rtMap.values()].sort((a, b) => b.flights.size - a.flights.size || b.wb - a.wb || b.count - a.count).slice(0, 18);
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
    const ori = document.getElementById("routeOrigin").value.trim().toUpperCase();
    const dst = document.getElementById("routeDest").value.trim().toUpperCase();
    const bidir = document.getElementById("routeBidir").checked;
    const sameCity = document.getElementById("routeSameCity")?.checked ?? true;
    if (ori.length !== 3 || dst.length !== 3) return toast("请输入 3 位机场三字码（如 CKG、PEK）");

    const oriSet = new Set(expandCityAirports(ori, sameCity));
    const dstSet = new Set(expandCityAirports(dst, sameCity));

    const matched = state.records.filter((r) =>
      bidir
        ? (oriSet.has(r.origin) && dstSet.has(r.destination)) || (dstSet.has(r.origin) && oriSet.has(r.destination))
        : oriSet.has(r.origin) && dstSet.has(r.destination)
    );
    const area = document.getElementById("routeResultArea");
    if (!matched.length) {
      area.innerHTML = `<div class="card empty-box">近 30 天云端暂未捕获 ${esc([...oriSet].join("/"))} ${bidir ? "⇄" : "→"} ${esc([...dstSet].join("/"))} 的匹配记录，可点击上方热门航线查看。</div>`;
      return;
    }

    const fns = [...new Set(matched.map((r) => r.flight_no))];
    const list = fns
      .map((fn) => analyzeFlightLocal(fn, 30))
      .filter((x) => x.found)
      .sort((a, b) => b.wbRate - a.wbRate || b.score - a.score || b.total - a.total);

    const oriLabel = oriSet.size > 1 ? [...oriSet].join("/") : `${apName(ori)}(${ori})`;
    const dstLabel = dstSet.size > 1 ? [...dstSet].join("/") : `${apName(dst)}(${dst})`;

    area.innerHTML = `
      <div class="card">
        <div class="card-head">
          <h3>📊 ${esc(oriLabel)} ${bidir ? "⇄" : "→"} ${esc(dstLabel)}</h3>
          <span class="badge badge-info">共 ${list.length} 个航班</span>
        </div>
        <div id="mChartRoute" class="chart-box"></div>
      </div>

      <div class="card mt-12">
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>航班</th><th>航司</th><th>方向</th><th>主力机型</th><th>宽体率</th><th>样本</th></tr>
            </thead>
            <tbody>
              ${list
                .map(
                  (f) => `
                <tr>
                  <td><button class="link-btn mono" data-jump-fn="${esc(f.flight_no)}">${esc(f.flight_no)}</button></td>
                  <td>${esc(f.airline_name)}</td>
                  <td class="mono">${esc(f.origin)}→${esc(f.dest)}</td>
                  <td class="mono"><strong>${esc(f.dominant.code)}</strong></td>
                  <td class="mono" style="color:${f.wbRate >= 70 ? "var(--emerald)" : "var(--text)"}"><strong>${f.wbRate}%</strong></td>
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
        renderFlight(b.dataset.jumpFn);
      })
    );

    mountChart("mChartRoute", (t) => ({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis", backgroundColor: t.tipBg, borderColor: t.tipBorder, textStyle: { color: t.text } },
      legend: { top: 0, textStyle: { color: t.text, fontSize: 11 } },
      grid: { top: 34, right: 12, bottom: 44, left: 42 },
      xAxis: { type: "category", data: list.slice(0, 10).map((f) => `${f.flight_no}\n${f.dominant.code}`), axisLabel: { color: t.text, fontSize: 10, interval: 0 } },
      yAxis: { type: "value", max: 100, axisLabel: { color: t.muted, formatter: "{value}%" }, splitLine: { lineStyle: { color: t.split, type: "dashed" } } },
      series: [
        { name: "宽体率%", type: "bar", data: list.slice(0, 10).map((f) => f.wbRate), barMaxWidth: 24, itemStyle: { color: "#10b981", borderRadius: [5, 5, 0, 0] } },
        { name: "稳定度", type: "bar", data: list.slice(0, 10).map((f) => f.score), barMaxWidth: 24, itemStyle: { color: "#38bdf8", borderRadius: [5, 5, 0, 0] } },
      ],
    }));
  }

  // ==================== Tab 3: Aircraft & Liveries ====================
  function renderRecentRegs() {
    const regs = [...new Set(state.records.filter((r) => r.registration && r.is_widebody).map((r) => r.registration))].slice(0, 16);
    const wrap = document.getElementById("recentRegsWrap");
    wrap.innerHTML = regs
      .map((reg) => `<button class="pill mono" data-reg="${esc(reg)}" type="button">${esc(reg)}</button>`)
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
        const cnt = state.records.filter((r) => r.registration === f.registration).length;
        return `
          <div class="reg-tile special" data-reg="${esc(f.registration)}">
            <div class="reg-tile-top">
              <strong class="mono" style="color:var(--accent)">${esc(f.registration)}</strong>
              <span class="badge badge-info">${esc(f.aircraft_icao)}</span>
            </div>
            <div class="mt-6"><span class="badge badge-gold">🎨 ${esc(f.livery_name)}</span></div>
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

  function renderReg(rawReg) {
    const reg = (rawReg || "").trim().toUpperCase();
    if (!reg) return;
    state.currentReg = reg;
    document.getElementById("regInput").value = reg;
    const fl = state.bundle.fleet?.[reg] || null;
    const rows = state.records
      .filter((r) => r.registration === reg)
      .sort((a, b) => b.flight_date.localeCompare(a.flight_date));
    const area = document.getElementById("regResultArea");

    const acCode = fl?.aircraft_icao || rows[0]?.actual_aircraft || "";
    area.innerHTML = `
      <div class="card">
        <div class="hero-route">
          <div>
            <span class="flight-big mono">${esc(reg)}</span>
            ${acCode ? `<span class="badge badge-info" style="margin-left:6px;">${esc(acCode)}</span>` : ""}
            ${fl?.is_special_livery ? `<span class="badge badge-gold" style="margin-left:4px;">🎨 ${esc(fl.livery_name)}</span>` : ""}
          </div>
          <span class="badge badge-real">云端捕获 ${rows.length} 班</span>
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
                        <td><button class="link-btn mono" data-jump-fn="${esc(r.flight_no)}">${esc(r.flight_no)}</button></td>
                        <td class="mono">${esc(r.origin || "-")}→${esc(r.destination || "-")}</td>
                        <td class="mono">${esc(r.actual_aircraft)}</td>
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
    area.querySelectorAll("[data-jump-fn]").forEach((b) =>
      b.addEventListener("click", () => {
        switchTab("flight");
        renderFlight(b.dataset.jumpFn);
      })
    );
  }

  // ==================== Tab 4: Cloud Overview & Optional Browser-Local AI ====================
  function renderCloudOverview() {
    const st = state.bundle.stats;
    const cs = state.bundle.cloud_status || {};
    document.getElementById("cloudKpiGrid").innerHTML = `
      <div class="kpi-box"><div class="kpi-label">真实总记录</div><div class="kpi-val mono" style="color:var(--emerald)">${st.total_records}</div><div class="kpi-sub">近 ${st.days_stored} 天滚动</div></div>
      <div class="kpi-box"><div class="kpi-label">覆盖航班数</div><div class="kpi-val mono">${st.unique_flights}</div><div class="kpi-sub">已识别航线 ${st.unique_routes}</div></div>
      <div class="kpi-box"><div class="kpi-label">宽体机记录</div><div class="kpi-val mono" style="color:var(--accent)">${st.widebody_records}</div><div class="kpi-sub">独立注册号 ${st.unique_registrations}</div></div>
      <div class="kpi-box"><div class="kpi-label">保留窗口</div><div class="kpi-val mono">${state.bundle.retention_days} 天</div><div class="kpi-sub">超期自动清理</div></div>
    `;

    const zoneNames = {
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
        xAxis: { type: "category", data: topAc.map((x) => x.code), axisLabel: { color: t.text, fontSize: 10 } },
        yAxis: { type: "value", axisLabel: { color: t.muted }, splitLine: { lineStyle: { color: t.split, type: "dashed" } } },
        series: [{ type: "bar", barMaxWidth: 26, data: topAc.map((x) => x.count), itemStyle: { color: "#10b981", borderRadius: [6, 6, 0, 0] } }],
      }));
    }
  }

  function loadMobileAiUI() {
    const prov = localStorage.getItem("aeropattern_mobile_ai_provider") || "deepseek";
    const key = localStorage.getItem("aeropattern_mobile_ai_key") || "";
    document.getElementById("mobileAiProvider").value = prov;
    document.getElementById("mobileAiKey").value = "";
    document.getElementById("mobileAiStatus").textContent = key
      ? `✅ 本机已保存 ${prov} API Key（尾号 ****${key.slice(-4)}），仅存本机浏览器`
      : "当前未配置手机端 Key（不影响免费查看所有图表与规则结论）";
  }

  async function runMobileAiForFlight(d) {
    const prov = localStorage.getItem("aeropattern_mobile_ai_provider") || "deepseek";
    const key = localStorage.getItem("aeropattern_mobile_ai_key") || "";
    const out = document.getElementById("mobileAiOut");
    if (!key) {
      toast("请先在「☁️ 云端概览」底部填入你自己的 AI API Key");
      switchTab("cloud");
      return;
    }
    const btn = document.getElementById("btnMobileAiFlight");
    btn.disabled = true;
    btn.textContent = "⏳ AI 分析中...";
    out.innerHTML = `<div class="muted text-sm">正在直连 ${esc(prov)} 分析 ${esc(d.flight_no)}...</div>`;

    const prompt = `你是专业民航飞友顾问。请仅根据以下真实统计数据，用简洁中文 Markdown 输出 ${d.flight_no} (${d.origin || "?"}->${d.dest || "?"}) 的执飞规律研判（包含主力机型、宽体率、周期规律和购票建议，不要编造数据）：\n${JSON.stringify({
      flight_no: d.flight_no,
      total_flights: d.total,
      dominant: d.dominant,
      widebody_rate: d.wbRate,
      distribution: d.dist,
      weekday_matrix: d.wdMatrix,
      registrations: d.regs.slice(0, 6),
    })}`;

    try {
      let text = "";
      if (prov === "gemini") {
        const resp = await fetch(
          `https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=${encodeURIComponent(key)}`,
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
      out.innerHTML = `<div class="callout gold">调用失败：${esc(err.message)}（提示：部分模型接口在手机浏览器直连可能受跨域/代理限制，电脑本地版后端调用不受此限制）</div>`;
    } finally {
      btn.disabled = false;
      btn.textContent = "✨ AI 深度研判（使用本机 Key）";
    }
  }

  // ==================== Navigation & Init ====================
  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${tab}`));
    if (tab === "route") renderRouteCompare();
    if (tab === "aircraft" && !state.currentReg) renderReg("B-2001");
    if (tab === "cloud") renderCloudOverview();
    setTimeout(resizeCharts, 40);
  }

  function init() {
    applyTheme(localStorage.getItem("aeropattern_pages_theme") || "dark");
    loadMobileAiUI();

    document.getElementById("brandHome").addEventListener("click", () => switchTab("flight"));
    document.getElementById("btnThemeToggle").addEventListener("click", () =>
      applyTheme(getTheme() === "dark" ? "light" : "dark")
    );
    document.getElementById("btnReloadBundle").addEventListener("click", async () => {
      toast("正在刷新云端最新快照...");
      await loadBundle();
      toast("已刷新为最新云端数据");
    });

    document.querySelectorAll(".nav-item").forEach((b) =>
      b.addEventListener("click", () => switchTab(b.dataset.tab))
    );

    document.getElementById("btnSearchFlight").addEventListener("click", () =>
      renderFlight(document.getElementById("flightInput").value)
    );
    document.getElementById("flightInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") renderFlight(e.target.value);
    });
    document.getElementById("flightDays").addEventListener("change", () => {
      if (state.currentFlight) renderFlight(state.currentFlight);
    });
    document.querySelectorAll("[data-flight-filter]").forEach((b) =>
      b.addEventListener("click", () => {
        document.querySelectorAll("[data-flight-filter]").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        state.flightFilter = b.dataset.flightFilter;
        renderHotFlights();
      })
    );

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

    document.getElementById("btnSaveMobileAi").addEventListener("click", () => {
      const prov = document.getElementById("mobileAiProvider").value;
      const key = document.getElementById("mobileAiKey").value.trim();
      localStorage.setItem("aeropattern_mobile_ai_provider", prov);
      if (key) localStorage.setItem("aeropattern_mobile_ai_key", key);
      loadMobileAiUI();
      toast("已安全保存到本机浏览器");
    });
    document.getElementById("btnClearMobileAi").addEventListener("click", () => {
      localStorage.removeItem("aeropattern_mobile_ai_key");
      loadMobileAiUI();
      toast("已清除本机保存的 Key");
    });

    loadBundle();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
