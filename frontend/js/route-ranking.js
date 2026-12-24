// Shared by the desktop and Pages editions. Keep each pair of bars and its label together.
window.routeRankingOption = function (chart, t, rows, decorate) {
  const dom = chart.getDom();
  const width = dom.clientWidth;
  const count = rows.length;
  const slot = rows.reduce((w, [, model]) => Math.max(w, 24 + String(model).length * 8), 84);
  const grid = { top: 38, right: 16, bottom: 46, left: 50 };
  const plotWidth = width - grid.left - grid.right;
  const size = Math.min(count, Math.max(1, Math.floor(plotWidth / slot)));
  const scroll = count > size;
  dom.style.touchAction = scroll ? "pan-y" : "auto";
  const css = getComputedStyle(dom);
  const accent = css.getPropertyValue("--accent").trim();
  const green = css.getPropertyValue("--emerald").trim();
  const line = t.splitLine || t.split;
  const start = Math.min(chart.getOption()?.dataZoom?.[0]?.startValue ?? 0, count - size);
  const zoom = { xAxisIndex: 0, startValue: start, endValue: start + size - 1, zoomLock: true };

  // Keep the same lazy images and fallback behavior as the flight links.
  // Only create labels for the visible part of the category axis.
  dom.style.position = "relative";
  let labels = dom.querySelector(".rank-labels");
  if (!labels) {
    labels = document.createElement("div");
    labels.className = "rank-labels";
    dom.append(labels);
  }
  labels.style.left = grid.left + "px";
  labels.style.right = grid.right + "px";
  labels.style.color = t.text;
  function flightLabel([flight, model]) {
    const cell = document.createElement("div");
    const number = document.createElement("span");
    number.textContent = flight;
    decorate(number);
    cell.append(number, document.createElement("br"), "(" + model + ")");
    return cell;
  }
  function showLabels(index) {
    labels.replaceChildren(...rows.slice(index, index + size).map(flightLabel));
  }

  let nav = dom.nextElementSibling;
  if (!nav?.classList.contains("rank-nav")) {
    nav = document.createElement("div");
    nav.className = "rank-nav";
    nav.style.cssText = "align-items:center;justify-content:center;gap:10px;flex-wrap:wrap;margin-top:8px";
    nav.innerHTML = `<input type="range" min="0" step="1" aria-label="排行起始名次"
      style="width:100%;height:26px;margin:0;cursor:pointer;accent-color:var(--accent)">
      <button type="button" class="btn btn-ghost btn-sm">‹ 上一组</button>
      <span class="mono" aria-live="polite" style="font-size:12px;color:var(--muted, var(--text-muted))"></span>
      <button type="button" class="btn btn-ghost btn-sm">下一组 ›</button>`;
    dom.after(nav);
  }
  nav.style.display = scroll ? "flex" : "none";
  chart.off("datazoom");
  dom.ontouchstart = dom.ontouchend = null;
  if (scroll) {
    const [slider, prev, label, next] = nav.children;
    slider.max = count - size;
    slider.oninput = () => move(Number(slider.value) - first);
    let first = start;
    function update(index) {
      first = index;
      showLabels(index);
      label.textContent = `${first + 1}–${first + size} / ${count} 班`;
      slider.value = first;
      slider.setAttribute("aria-valuetext", label.textContent);
      prev.disabled = first === 0;
      next.disabled = first + size >= count;
    }
    function move(delta) {
      const index = Math.max(0, Math.min(count - size, first + delta));
      chart.dispatchAction({type: "dataZoom", startValue: index, endValue: index + size - 1});
    }
    // A short swipe may round to zero on a narrow chart with few categories.
    let swipe;
    dom.ontouchstart = e => {
      swipe = e.touches.length === 1 ? { x: e.touches[0].clientX, first } : null;
    };
    dom.ontouchend = e => {
      if (!swipe || e.touches.length) return;
      const dx = swipe.x - e.changedTouches[0].clientX;
      if (Math.abs(dx) >= 24) {
        const steps = Math.max(1, Math.round(Math.abs(dx) * size / plotWidth));
        move(swipe.first + Math.sign(dx) * steps - first);
      }
      swipe = null;
    };
    prev.onclick = () => move(-size);
    next.onclick = () => move(size);
    chart.on("datazoom", () => update(chart.getOption().dataZoom[0].startValue));
    update(start);
  } else showLabels(0);

  return {
    backgroundColor: "transparent",
    animationDurationUpdate: 120,
    tooltip: {
      trigger: "axis", confine: true, axisPointer: { type: "shadow" },
      formatter(items) {
        const row = rows[items[0].dataIndex];
        const box = flightLabel(row);
        box.append(document.createElement("br"), row[4]);
        for (const item of items) {
          const line = document.createElement("div");
          const metric = item.seriesIndex === 0 ? row[2] ?? "机型待核" : row[3] ?? "样本不足";
          line.textContent = item.seriesName + "  " + metric;
          box.append(line);
        }
        return box;
      },
      backgroundColor: t.tooltipBg || t.tipBg, borderColor: t.tooltipBorder || t.tipBorder,
      textStyle: { color: t.text },
    },
    legend: { top: 0, textStyle: { color: t.text, fontSize: width < 420 ? 11 : 12 } },
    grid,
    dataZoom: scroll ? [
      { ...zoom, type: "inside", zoomOnMouseWheel: false, moveOnMouseWheel: false,
        moveOnMouseMove: true, preventDefaultMouseMove: false },
    ] : [],
    xAxis: {
      type: "category", data: rows.map(([flight, model]) => `${flight}\n(${model})`),
      axisLabel: { show: false },
      axisLine: { lineStyle: { color: line } },
    },
    yAxis: { type: "value", min: 0, max: 100, splitNumber: 5,
      axisLabel: { color: t.muted, formatter: "{value}%" },
      splitLine: { lineStyle: { color: line, type: "dashed" } } },
    series: ["宽体率 (%)", "稳定度评分"].map((name, i) => ({
      name, type: "bar", data: rows.map(row => row[i + 2]), barMaxWidth: 28,
      itemStyle: { color: i ? accent : green, borderRadius: [5, 5, 0, 0] },
    })),
  };
};
