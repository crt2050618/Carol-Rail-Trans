// Shared by the FastAPI and Pages clients. History stays in browser storage.
window.AeroLibrary = (() => {
  "use strict";
  const key = "aeropattern.flightHistory.v1";
  const catalogUrl = new URL("../liveries.json", document.currentScript.src);
  const byId = id => document.getElementById(id);
  const compact = s => String(s).toUpperCase().replace(/[\s_-]/g, "");
  const valid = s => typeof s === "string" && /^[A-Z0-9]{2,3}\d{1,5}[A-Z]?$/.test(s);
  let recent = [], onFlight, onReg, catalog, loading;
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  function button(label, action, cls = "lib-action") {
    const b = el("button", cls, label);
    b.type = "button";
    b.onclick = action;
    return b;
  }
  function link(label, href) {
    const a = el("a", "", label);
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }
  function readHistory() {
    try {
      const list = JSON.parse(localStorage.getItem(key) || "[]");
      if (Array.isArray(list)) recent = [...new Set(list.filter(valid))].slice(0, 25);
    } catch { /* session-only fallback */ }
  }
  function renderHistory() {
    const root = byId("flightHistory");
    const title = el("div", "lib-line");
    title.append(el("strong", "", "查询历史"), el("small", "", recent.length + " / 25"));
    if (recent.length) title.append(button("清空", () => {
      if (confirm("清空此浏览器的航班查询历史？")) save([]);
    }));
    const rail = el("div", "lib-rail");
    if (!recent.length) rail.append(el("small", "", "查过的航班会保存在此浏览器，最多 25 条"));
    for (const fn of recent) {
      const chip = el("span", "lib-chip");
      const del = button("×", () => save(recent.filter(x => x !== fn)), "lib-remove");
      del.setAttribute("aria-label", "删除 " + fn);
      chip.append(button(fn, () => onFlight(fn), "mono"), del);
      rail.append(chip);
    }
    root.replaceChildren(title, rail);
  }
  function save(next) {
    recent = next;
    try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* keep in memory */ }
    renderHistory();
  }
  function remember(raw) {
    const fn = compact(raw);
    if (valid(fn)) save([fn, ...recent.filter(x => x !== fn)].slice(0, 25));
  }
  function init(flight, reg) {
    onFlight = flight;
    onReg = reg;
    readHistory();
    renderHistory();
    window.addEventListener("storage", event => {
      if (event.key === key || event.key === null) {
        readHistory();
        renderHistory();
      }
    });
  }

  // Query only cards in the viewport. The API returns a photo of the
  // registration, which may show a different paint scheme or previous owner.
  const photos = new Map();
  async function alternatePhoto(box) {
    const reg = box.dataset.reg;
    const fallback = () => box.replaceChildren(link("在 JetPhotos 查看 " + reg + " ↗",
      "https://www.jetphotos.com/registration/" + encodeURIComponent(reg)));
    try {
      const key = "db:" + reg;
      if (!photos.has(key)) photos.set(key, fetch("https://api.adsbdb.com/v0/aircraft/" +
        encodeURIComponent(reg), {signal: AbortSignal.timeout(8000), credentials: "omit"})
        .then(r => r.ok ? r.json() : null));
      const aircraft = (await photos.get(key))?.response?.aircraft;
      if (!aircraft || compact(aircraft.registration) !== compact(reg)) return fallback();
      const src = new URL(aircraft.url_photo);
      if (src.origin !== "https://image.airport-data.com" || !/^\/aircraft\/\d+\.jpg$/.test(src.pathname)) return fallback();
      const a = link("", src.href);
      const img = el("img");
      img.alt = reg + " 注册号照片";
      img.onerror = fallback;
      img.src = src.href;
      a.append(img, el("small", "", "Airport-Data.com · ADSBdb"));
      box.replaceChildren(a);
    } catch {
      photos.delete("db:" + reg);
      fallback();
    }
  }
  async function showPhoto(box) {
    const reg = box.dataset.reg;
    const fail = () => alternatePhoto(box);
    try {
      if (!photos.has(reg)) photos.set(reg, fetch("https://api.planespotters.net/pub/photos/reg/" +
        encodeURIComponent(reg), {signal: AbortSignal.timeout(10000), credentials: "omit"})
        .then(r => r.ok ? r.json() : null));
      const result = await photos.get(reg);
      const photo = result?.photos?.find(p => {
        const url = new URL(p.link);
        const slug = url.pathname.split("/")[3] || "";
        return url.origin === "https://www.planespotters.net" &&
          (slug.toUpperCase().startsWith(reg + "-") || slug.toUpperCase().startsWith(compact(reg) + "-"));
      });
      const src = photo?.thumbnail_large?.src || photo?.thumbnail?.src;
      if (!src || new URL(src).origin !== "https://t.plnspttrs.net") return fail();
      const a = link("", photo.link);
      const img = el("img");
      img.alt = reg + " 注册号照片";
      img.onerror = fail;
      img.src = src;
      a.append(img, el("small", "", "© " + photo.photographer + " / Planespotters.net"));
      box.replaceChildren(a);
    } catch {
      photos.delete(reg);
      fail();
    }
  }
  const observer = typeof IntersectionObserver === "undefined" ? null :
    new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) {
        observer.unobserve(entry.target);
        showPhoto(entry.target);
      }
    });
  function card([model, reg, paint]) {
    const item = el("article", "lib-plane");
    const photo = el("div", "lib-photo", reg);
    photo.dataset.reg = reg;
    if (observer) observer.observe(photo);
    else photo.replaceChildren(button("加载照片", () => showPhoto(photo)));
    const head = el("div", "lib-line");
    head.append(button(reg, () => onReg(reg), "lib-reg mono"), el("small", "", model));
    const actions = el("div", "lib-line");
    const id = catalog.photos[reg];
    actions.append(button("执飞记录", () => onReg(reg)),
      link("JetPhotos ↗", "https://www.jetphotos.com/registration/" + encodeURIComponent(reg)));
    if (id) actions.append(link("彩绘实拍 ↗", "https://www.jetphotos.com/photo/" + id));
    item.append(photo, head, el("strong", "lib-paint", paint), actions);
    return item;
  }
  function logo(a) {
    const icon = el("span", "lib-logo", a.code || a.name.slice(0, 2).toUpperCase());
    if (a.code) {
      const img = el("img");
      img.loading = "lazy";
      img.alt = "";
      img.referrerPolicy = "no-referrer";
      img.onerror = () => img.remove();
      img.src = "https://images.kiwi.com/airlines/64x64/" + a.code + ".png";
      icon.append(img);
    }
    return icon;
  }
  function draw() {
    const root = byId("panel-liveries");
    root.innerHTML = `
      <div class="card lib-intro">
        <div class="lib-line"><h2>彩绘机档案</h2><strong id="libCount" aria-live="polite"></strong></div>
        <div class="lib-filters">
          <input id="libQuery" type="search" autocomplete="off" aria-label="搜索彩绘机" placeholder="航司、机型、注册号或主题，如 东航 / B-5976"/>
          <select id="libScope" aria-label="涂装范围"><option value="">全部主题</option><option value="paint">排除标注为贴纸的记录</option><option value="history">标注为历史的记录</option></select>
        </div>
        <small id="libSource"></small>
      </div>
      <div class="lib-layout">
        <div id="libAirlines" class="card" aria-label="航空公司"></div>
        <div id="libFleet" class="card"></div>
      </div>`;
    byId("libSource").append(link("Airport Webcams 名录 ↗", catalog.source),
      " · " + catalog.updated + "，另含历史实拍。照片按注册号查询，拍摄时的涂装可能不同。");
    const query = byId("libQuery"), scope = byId("libScope");
    const list = byId("libAirlines"), fleet = byId("libFleet");
    let selected, model = "";
    function display(a) {
      observer?.disconnect();
      fleet.replaceChildren();
      if (!a) {
        fleet.append(el("p", "", "没有匹配的档案，试试注册号或航司二字码。"));
        return;
      }
      selected = a.name;
      const heading = el("div", "lib-line");
      heading.append(logo(a), el("h3", "", a.zh || a.name));
      fleet.append(heading, el("small", "", [a.zh && a.name, a.code].filter(Boolean).join(" · ")));
      const types = new Map();
      for (const row of a.planes) {
        if (!types.has(row[0])) types.set(row[0], []);
        types.get(row[0]).push(row);
      }
      const rail = el("div", "lib-rail");
      for (const type of ["", ...types.keys()]) {
        const count = type ? types.get(type).length : a.planes.length;
        const btn = button((type || "全部") + " · " + count, () => {
          const left = rail.scrollLeft;
          model = type;
          display(a);
          fleet.querySelector(".lib-rail").scrollLeft = left;
        }, "lib-model");
        btn.setAttribute("aria-pressed", String(type === model));
        rail.append(btn);
      }
      fleet.append(rail);
      for (const [type, rows] of types) {
        if (model && type !== model) continue;
        const grid = el("div", "lib-grid");
        grid.append(...rows.map(card));
        fleet.append(el("h4", "", type + " · " + rows.length + " 架"), grid);
      }
    }
    function filter() {
      const terms = query.value.trim().split(/\s+/).map(compact);
      const matches = [];
      let count = 0;
      for (const a of catalog.airlines) {
        const prefix = compact([a.name, a.zh, a.code].join("/"));
        const planes = a.planes.filter(row => {
          if (scope.value === "paint" && row[2].includes("贴纸")) return false;
          if (scope.value === "history" && !row[2].includes("历史")) return false;
          const text = prefix + "/" + compact(row.join("/"));
          return terms.every(t => text.includes(t));
        });
        if (planes.length) matches.push({...a, planes});
        count += planes.length;
      }
      const exact = a => Boolean(a.code && a.code === terms[0]);
      matches.sort((a,b) => Number(exact(b)) - Number(exact(a)) ||
        b.planes.length - a.planes.length || a.name.localeCompare(b.name));
      byId("libCount").textContent = matches.length + " 家航司 · " + count + " 架";
      list.replaceChildren();
      list.hidden = !count;
      model = "";
      const first = matches.find(exact) ||
        matches.find(a => a.name === selected) || matches.find(a => a.code === "MU") || matches[0];
      if (first) matches.unshift(...matches.splice(matches.indexOf(first), 1));
      for (const a of matches) {
        const b = button("", () => {
          list.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
          b.setAttribute("aria-pressed", "true");
          model = "";
          display(a);
        }, "lib-airline");
        const label = el("span", "", a.zh || a.name);
        label.append(el("small", "", [a.code, a.zh && a.name].filter(Boolean).join(" · ")));
        b.append(logo(a), label, el("strong", "", a.planes.length));
        b.setAttribute("aria-pressed", String(a === first));
        list.append(b);
      }
      list.scrollTop = 0;
      display(first);
    }
    query.oninput = scope.onchange = filter;
    filter();
  }
  async function open() {
    if (catalog || loading) return;
    loading = true;
    const root = byId("panel-liveries");
    root.textContent = "正在加载彩绘机档案…";
    try {
      const response = await fetch(catalogUrl, {cache:"no-cache"});
      if (!response.ok) throw new Error();
      catalog = await response.json();
      draw();
    } catch {
      catalog = null;
      root.replaceChildren(button("档案加载失败，点击重试", open));
    } finally {
      loading = false;
    }
  }
  return {init, remember, open, latest: () => recent[0]};
})();
