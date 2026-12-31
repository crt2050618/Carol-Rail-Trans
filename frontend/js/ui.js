/* Shared UI utilities: escaping, source badges, lightweight Markdown renderer, theme & toasts */
window.AeroUI = (() => {
  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, type = "info", duration = 3600) {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      setTimeout(() => el.remove(), 220);
    }, duration);
  }

  function sourceBadge(source, flight) {
    const map = {
      demo: ["示例演示", "badge-demo"],
      adsb_lol: ["实时雷达", "badge-real"],
      airline_hna: ["航司动态", "badge-real"],
      airline_3u: ["川航实况", "badge-real"],
      airline_tv: ["藏航联合核验", "badge-real"],
      airline_cz: ["南航实况", "badge-real"],
      verified_history: ["历史实飞核验", "badge-real"],
      trip_history: [source === "trip_history" ? AeroLibrary.equipmentLabel(flight) : "", "badge-real"],
      airport_ctu: ["双流机场与雷达", "badge-real"],
      airport_syx: ["三亚凤凰机场", "badge-real"],
      airport_hak: ["海口美兰机场与雷达", "badge-real"],
      airport_xmn: ["厦门高崎机场与雷达", "badge-real"],
      airport_hgh: ["杭州萧山机场与雷达", "badge-real"],
      airport_hyn: ["台州机场", "badge-real"],
      adsb_trace: ["归档轨迹", "badge-real"],
      radar_segment: ["雷达连续观测", "badge-real"],
      opensky: ["OpenSky", "badge-real"],
      manual_import: ["手动导入", "badge-info"],
      ai_vision_import: ["AI 识图", "badge-info"],
      variflight: ["飞常准", "badge-real"],
      aerodatabox: ["AeroDataBox", "badge-real"],
      fr24: ["FR24", "badge-real"],
    };
    const [label, cls] = map[source] || [source || "未知", ""];
    const note = source === "trip_history" ? ' title="起降以实际承运航司为准，机型核对采用 Trip.com 已到达记录，部分数据由 VariFlight 提供。"' : "";
    return `<span class="badge ${cls}"${note}>${esc(label)}</span>`;
  }

  function gradeBadge(grade, label) {
    if (!grade) return '<span class="badge badge-gold">样本不足</span>';
    const cls =
      grade === "S"
        ? "badge-wide"
        : grade === "A"
        ? "badge-info"
        : grade === "B"
        ? "badge-gold"
        : "badge-danger";
    return `<span class="badge ${cls}">${esc(grade)} 级 · ${esc(label || "")}</span>`;
  }

  function weekdayFromIso(isoDate) {
    if (!isoDate) return "";
    const parts = isoDate.split("-").map(Number);
    if (parts.length !== 3) return "";
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    return ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][d.getDay()] || "";
  }

  /** Safe lightweight Markdown renderer for AI analysis reports */
  function renderMarkdown(md) {
    if (!md) return "";
    const lines = esc(md).split(/\r?\n/);
    let html = "";
    let inList = false;

    const inlineFmt = (line) =>
      line
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/\*([^*]+)\*/g, "<em>$1</em>");

    for (const raw of lines) {
      const line = raw.trim();
      if (!line) {
        if (inList) {
          html += "</ul>";
          inList = false;
        }
        continue;
      }
      if (/^#{1,4}\s+/.test(line)) {
        if (inList) {
          html += "</ul>";
          inList = false;
        }
        const level = Math.min(4, line.match(/^#+/)[0].length);
        html += `<h${level}>${inlineFmt(line.replace(/^#+\s+/, ""))}</h${level}>`;
      } else if (/^[-*•]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
        if (!inList) {
          html += "<ul>";
          inList = true;
        }
        html += `<li>${inlineFmt(line.replace(/^([-*•]|\d+\.)\s+/, ""))}</li>`;
      } else {
        if (inList) {
          html += "</ul>";
          inList = false;
        }
        html += `<p>${inlineFmt(line)}</p>`;
      }
    }
    if (inList) html += "</ul>";
    return html;
  }

  function getTheme() {
    return document.documentElement.getAttribute("data-theme") || "dark";
  }

  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    localStorage.setItem("aeropattern_theme", t);
    const icon = document.getElementById("themeToggleIcon");
    const label = document.getElementById("themeToggleLabel");
    if (icon) icon.innerHTML = t === "dark" ? '<ap-icon name="sun"></ap-icon>' : '<ap-icon name="moon"></ap-icon>';
    if (label) label.textContent = t === "dark" ? "浅色模式" : "雷达深色";
  }

  function initTheme() {
    const saved = localStorage.getItem("aeropattern_theme") || "dark";
    applyTheme(saved);
  }

  return {
    esc,
    showToast,
    sourceBadge,
    gradeBadge,
    weekdayFromIso,
    renderMarkdown,
    getTheme,
    applyTheme,
    initTheme,
  };
})();
