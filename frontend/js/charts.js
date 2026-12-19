/* Theme-aware ECharts visualizations for AeroPattern */
window.AeroCharts = (() => {
  const registry = new Map(); // containerId -> { instance, renderFn }

  const PALETTE = [
    "#38bdf8",
    "#10b981",
    "#f59e0b",
    "#a78bfa",
    "#fb7185",
    "#2dd4bf",
    "#60a5fa",
    "#f97316",
  ];

  function themeTokens() {
    const isDark = window.AeroUI.getTheme() === "dark";
    return {
      isDark,
      text: isDark ? "#dbeafe" : "#1e293b",
      muted: isDark ? "#8ea4c2" : "#64748b",
      splitLine: isDark ? "rgba(148, 163, 184, 0.14)" : "rgba(15, 23, 42, 0.08)",
      tooltipBg: isDark ? "rgba(15, 25, 43, 0.96)" : "rgba(255, 255, 255, 0.98)",
      tooltipBorder: isDark ? "rgba(56, 189, 248, 0.4)" : "rgba(15, 23, 42, 0.14)",
      heatZero: isDark ? "#132036" : "#eef3f9",
      heatLow: isDark ? "#0c4a6e" : "#bae6fd",
      heatMid: isDark ? "#0284c7" : "#38bdf8",
      heatHigh: isDark ? "#38bdf8" : "#0b5ed7",
    };
  }

  function mount(containerId, buildOptionFn) {
    const dom = document.getElementById(containerId);
    if (!dom || typeof echarts === "undefined") return;
    let entry = registry.get(containerId);
    if (entry && entry.instance && entry.instance.getDom() !== dom) {
      entry.instance.dispose();
      entry = null;
    }
    const instance = entry ? entry.instance : echarts.init(dom);
    const renderFn = () => {
      const opt = buildOptionFn(themeTokens());
      instance.setOption(opt, true);
      instance.resize();
    };
    registry.set(containerId, { instance, renderFn });
    renderFn();
  }

  function dispose(containerId) {
    const entry = registry.get(containerId);
    if (entry) {
      entry.instance.dispose();
      registry.delete(containerId);
    }
  }

  function rethemeAll() {
    for (const { renderFn } of registry.values()) {
      try {
        renderFn();
      } catch {
        // ignore disposed doms
      }
    }
  }

  function resizeAll() {
    for (const { instance } of registry.values()) {
      try {
        instance.resize();
      } catch {
        // ignore
      }
    }
  }

  window.addEventListener("resize", resizeAll);

  function renderWeekdayHeatmap(containerId, data) {
    const weekdays = data.weekday_matrix.map((w) => w.weekday_label);
    const acCodes = data.top_aircraft_codes || [];
    const points = [];
    let maxVal = 1;

    acCodes.forEach((ac, yIdx) => {
      data.weekday_matrix.forEach((w, xIdx) => {
        const val = (w.counts && w.counts[ac]) || 0;
        if (val > maxVal) maxVal = val;
        points.push([xIdx, yIdx, val]);
      });
    });

    mount(containerId, (t) => ({
      backgroundColor: "transparent",
      tooltip: {
        position: "top",
        backgroundColor: t.tooltipBg,
        borderColor: t.tooltipBorder,
        textStyle: { color: t.text },
        formatter: (p) => {
          const wd = weekdays[p.value[0]];
          const ac = acCodes[p.value[1]];
          const cnt = p.value[2];
          const wdRow = data.weekday_matrix[p.value[0]];
          const pct = wdRow.total ? ((cnt * 100) / wdRow.total).toFixed(0) : 0;
          return `<strong>${wd} · ${ac}</strong><br/>统计区间内所有${wd}合计 ${wdRow.total} 班（每天仅1班）<br/>其中 ${ac} 累计执飞 <strong>${cnt} 次</strong>（占 ${pct}%）`;
        },
      },
      grid: { top: 20, right: 20, bottom: 42, left: 68 },
      xAxis: {
        type: "category",
        data: weekdays,
        splitArea: { show: false },
        axisLabel: { color: t.text, fontWeight: 600 },
        axisLine: { lineStyle: { color: t.splitLine } },
      },
      yAxis: {
        type: "category",
        data: acCodes,
        splitArea: { show: false },
        axisLabel: { color: t.text, fontWeight: 700, fontFamily: "Consolas, monospace" },
        axisLine: { lineStyle: { color: t.splitLine } },
      },
      visualMap: {
        min: 0,
        max: maxVal,
        calculable: false,
        orient: "horizontal",
        left: "center",
        bottom: 2,
        itemWidth: 12,
        itemHeight: 90,
        textStyle: { color: t.muted, fontSize: 11 },
        inRange: { color: [t.heatZero, t.heatLow, t.heatMid, t.heatHigh] },
      },
      series: [
        {
          type: "heatmap",
          data: points,
          itemStyle: { borderRadius: 6, borderColor: t.isDark ? "#0f192b" : "#ffffff", borderWidth: 3 },
          label: {
            show: true,
            formatter: (p) => (p.value[2] > 0 ? `${p.value[2]}次` : ""),
            color: t.isDark ? "#f8fafc" : "#0f172a",
            fontWeight: 700,
          },
        },
      ],
    }));
  }

  function renderAircraftDonut(containerId, data) {
    const items = (data.aircraft_distribution || []).map((d, idx) => ({
      name: `${d.aircraft_code} (${d.short_name})`,
      value: d.count,
      percentage: d.percentage,
      is_widebody: d.is_widebody,
      itemStyle: { color: PALETTE[idx % PALETTE.length] },
    }));

    mount(containerId, (t) => ({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        backgroundColor: t.tooltipBg,
        borderColor: t.tooltipBorder,
        textStyle: { color: t.text },
        formatter: (p) =>
          `<strong>${p.name}</strong><br/>执飞 ${p.value} 班 (${p.data.percentage}%)<br/>${
            p.data.is_widebody ? "宽体客机" : "窄体/支线客机"
          }`,
      },
      legend: {
        bottom: 0,
        textStyle: { color: t.muted, fontSize: 12 },
      },
      series: [
        {
          type: "pie",
          radius: ["48%", "74%"],
          center: ["50%", "44%"],
          avoidLabelOverlap: true,
          itemStyle: { borderRadius: 7, borderColor: t.isDark ? "#0f192b" : "#ffffff", borderWidth: 2 },
          label: {
            show: true,
            color: t.text,
            formatter: (p) => `${p.data.percentage}%`,
            fontWeight: 700,
          },
          data: items,
        },
      ],
    }));
  }

  function renderFlightTimeline(containerId, data) {
    const records = [...(data.records || [])].reverse(); // chronological left -> right
    const acCodes = data.top_aircraft_codes || [];
    const colorMap = {};
    acCodes.forEach((c, idx) => {
      colorMap[c] = PALETTE[idx % PALETTE.length];
    });

    const dates = records.map((r) => r.flight_date.slice(5)); // MM-DD
    const barData = records.map((r) => {
      const swapped = r.scheduled_aircraft && r.scheduled_aircraft !== r.actual_aircraft;
      return {
        value: r.is_widebody ? 2 : 1,
        raw: r,
        itemStyle: {
          color: colorMap[r.actual_aircraft] || "#94a3b8",
          borderColor: swapped ? "#fb7185" : "transparent",
          borderWidth: swapped ? 2.5 : 0,
          borderRadius: [5, 5, 0, 0],
        },
      };
    });

    mount(containerId, (t) => ({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: t.tooltipBg,
        borderColor: t.tooltipBorder,
        textStyle: { color: t.text },
        formatter: (params) => {
          const item = params[0]?.data?.raw;
          if (!item) return "";
          const swapped = item.scheduled_aircraft && item.scheduled_aircraft !== item.actual_aircraft;
          return [
            `<strong>${item.flight_date} (${window.AeroUI.weekdayFromIso(item.flight_date)}) · 当日执飞 1 班</strong>`,
            `实际机型：<strong>${item.actual_aircraft}</strong> ${item.is_widebody ? "(宽体客机)" : "(窄体/支线)"}`,
            item.scheduled_aircraft ? `计划机型：${item.scheduled_aircraft}${swapped ? " ⚠️ 发生换机" : ""}` : "",
            item.registration ? `注册号：${item.registration}${item.livery_name ? " · 🎨 " + item.livery_name : ""}` : "",
          ]
            .filter(Boolean)
            .join("<br/>");
        },
      },
      grid: { top: 24, right: 16, bottom: 32, left: 54 },
      xAxis: {
        type: "category",
        data: dates,
        axisLabel: { color: t.muted, fontSize: 11 },
        axisLine: { lineStyle: { color: t.splitLine } },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 2.3,
        interval: 1,
        axisLabel: {
          color: t.muted,
          formatter: (v) => (v === 2 ? "宽体" : v === 1 ? "窄体" : ""),
        },
        splitLine: { lineStyle: { color: t.splitLine, type: "dashed" } },
      },
      series: [
        {
          type: "bar",
          barMaxWidth: 20,
          data: barData,
          label: {
            show: records.length <= 28,
            position: "top",
            color: t.muted,
            fontSize: 10,
            formatter: (p) => p.data.raw.actual_aircraft,
          },
        },
      ],
    }));
  }

  function renderRouteComparison(containerId, routeData) {
    const flights = routeData.flights || [];
    const labels = flights.map((f) => `${f.flight_no}\n(${f.dominant_aircraft})`);
    const wbRates = flights.map((f) => f.widebody_rate);
    const stabScores = flights.map((f) => f.stability_score);

    mount(containerId, (t) => ({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: t.tooltipBg,
        borderColor: t.tooltipBorder,
        textStyle: { color: t.text },
      },
      legend: {
        top: 0,
        textStyle: { color: t.text },
      },
      grid: { top: 38, right: 20, bottom: 48, left: 48 },
      xAxis: {
        type: "category",
        data: labels,
        axisLabel: { color: t.text, fontWeight: 600, interval: 0 },
        axisLine: { lineStyle: { color: t.splitLine } },
      },
      yAxis: {
        type: "value",
        max: 100,
        axisLabel: { color: t.muted, formatter: "{value}%" },
        splitLine: { lineStyle: { color: t.splitLine, type: "dashed" } },
      },
      series: [
        {
          name: "宽体率 (%)",
          type: "bar",
          data: wbRates,
          barMaxWidth: 30,
          itemStyle: { color: "#10b981", borderRadius: [6, 6, 0, 0] },
        },
        {
          name: "稳定度评分",
          type: "bar",
          data: stabScores,
          barMaxWidth: 30,
          itemStyle: { color: "#38bdf8", borderRadius: [6, 6, 0, 0] },
        },
      ],
    }));
  }

  return {
    renderWeekdayHeatmap,
    renderAircraftDonut,
    renderFlightTimeline,
    renderRouteComparison,
    rethemeAll,
    resizeAll,
    dispose,
  };
})();
