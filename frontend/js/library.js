// Shared by the FastAPI and Pages clients. Online clients optionally attach account sync.
window.AeroLibrary = (() => {
  "use strict";
  const key = "aeropattern.flightHistory.v1";
  const catalogUrl = new URL("../liveries.json", document.currentScript.src);
  const byId = id => document.getElementById(id);
  const compact = s => String(s).toUpperCase().replace(/[\s_-]/g, "");
  const valid = s => typeof s === "string" && /^[A-Z0-9]{2,3}\d{1,5}[A-Z]?$/.test(s);
  let recent = [], onFlight, onReg, catalog, loading, lastCheck = 0;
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
      if (confirm(window.AeroSync?.signedIn ? "从已登录设备删除当前显示的查询历史？" : "清空此浏览器的航班查询历史？")) save([]);
    }));
    const rail = el("div", "lib-rail");
    if (!recent.length) rail.append(el("small", "", "最近查询的航班会显示在这里，最多 25 条"));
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
    if (window.AeroSync) return window.AeroSync.change({kind:"forget", items:recent.filter(fn => !next.includes(fn))});
    recent = next;
    try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* keep in memory */ }
    renderHistory();
  }
  function remember(raw) {
    const fn = compact(raw);
    if (valid(fn) && window.AeroSync) return window.AeroSync.change({kind:"search",fn});
    if (valid(fn)) save([fn, ...recent.filter(x => x !== fn)].slice(0, 25));
  }
  const favoriteKey = "aeropattern.flightFavorites.v1";
  const favoriteLimit = 30;
  let favorites = [], notify, sessionOnly = false;

  // Newest first. Keep the saved leg for navigation, but count by flight number.
  function readFavorites() {
    if (sessionOnly) return;
    let data;
    try { data = localStorage.getItem(favoriteKey); }
    catch { sessionOnly = true; return; }
    favorites = [];
    try {
      const items = JSON.parse(data || "[]");
      if (!Array.isArray(items)) return;
      for (const item of items) {
        // Some real callsigns have multiple trailing letters, e.g. AIC6ZQ.
        if (typeof item?.fn !== "string" || !/^[A-Z0-9]{2,12}$/.test(item.fn)) continue;
        if (favorites.some(f => f.fn === item.fn)) continue;
        favorites.push(item);
        if (favorites.length === favoriteLimit) break;
      }
    } catch { /* Ignore corrupt browser data. */ }
  }

  function setFavorite(item, save) {
    if (!window.AeroSync) readFavorites();
    const next = favorites.filter(f => f.fn !== item.fn);
    if (save) next.unshift(item);
    const removed = next.length > favoriteLimit ? next.pop() : null;
    if (window.AeroSync) {
      if (!window.AeroSync.change({kind:save ? "add" : "remove", item})) return;
    } else favorites = next;
    if (!window.AeroSync && !sessionOnly) {
      try { localStorage.setItem(favoriteKey, JSON.stringify(favorites)); }
      catch { sessionOnly = true; }
    }
    renderFavorites();
    let msg = (save ? "已收藏 " : "已取消收藏 ") + item.fn;
    if (removed) msg += "，已自动移除最早收藏的 " + removed.fn;
    if (sessionOnly) msg += "。浏览器存储不可用，本次更改仅在当前页面有效";
    notify(msg);
  }

  function updateFavoriteButton(b) {
    const saved = favorites.some(f => f.fn === b.dataset.flight);
    b.setAttribute("aria-pressed", String(saved));
    b.title = (saved ? "取消收藏 " : "收藏 ") + b.dataset.flight;
    b.querySelector("span").textContent = saved ? "已收藏" : "收藏";
  }

  function favoriteButton({fn, origin, destination, iata, icao}) {
    const item = {fn: compact(fn), origin, destination, iata, icao};
    const b = button("", () => setFavorite(item, b.getAttribute("aria-pressed") !== "true"), "lib-favorite");
    b.dataset.flight = item.fn;
    const icon = el("ap-icon");
    icon.setAttribute("name", "bookmark");
    b.append(icon, el("span"));
    updateFavoriteButton(b);
    return b;
  }

  function renderFavorites() {
    byId("favoriteCount").textContent = favorites.length + " / " + favoriteLimit;
    const current = document.querySelector(".lib-favorite");
    if (current) updateFavoriteButton(current);
    const folder = byId("flightFavorites");
    const list = byId("favoriteList");
    list.replaceChildren();
    if (!folder.open) return;
    if (!favorites.length) {
      list.append(el("small", "", "暂无收藏。点击航班详情中的「收藏」即可加入。"));
    }
    for (const item of favorites) {
      const {fn, origin, destination} = item;
      const row = el("div", "lib-chip");
      const open = button("", () => {
        folder.open = false;
        onFlight(fn, origin && destination ? {origin, destination} : null);
      }, "lib-open");
      const number = el("strong", "mono", fn);
      addFlightLogo(number, item.iata, item.icao);
      open.append(number);
      if (origin && destination) open.append(el("small", "mono", origin + " → " + destination));
      const remove = button("×", () => setFavorite(item, false), "lib-remove");
      remove.setAttribute("aria-label", "取消收藏 " + fn);
      row.append(open, remove);
      list.append(row);
    }
  }

  function init(flight, reg, toast) {
    onFlight = flight;
    onReg = reg;
    notify = toast;
    readHistory();
    renderHistory();
    readFavorites();
    renderFavorites();
    byId("flightFavorites").ontoggle = renderFavorites;
    if (window.AeroSync) {
      window.AeroSync.init({favorites,history:recent}, data => {
        favorites = data.favorites;
        recent = data.history;
        renderFavorites();
        renderHistory();
      });
      return;
    }
    window.addEventListener("storage", event => {
      if (event.key === favoriteKey || event.key === null) {
        readFavorites();
        renderFavorites();
      }
      if (event.key === key || event.key === null) {
        readHistory();
        renderHistory();
      }
    });
  }

  // Query only cards in the viewport. The API returns a photo of the
  // registration, which may show a different paint scheme or previous owner.
  const photos = new Map();
  function registration(raw) {
    const text = String(raw || "").trim().toUpperCase();
    return /^B(?:\d{3,4}[A-Z0-9]?|\d[A-Z0-9]{3})$/.test(text) ? "B-" + text.slice(1) : text;
  }
  const validReg = reg => /^[A-Z0-9]{1,4}-?[A-Z0-9]{2,6}$/.test(reg || "") &&
    !/^(UNKNOWN|NONE|NULL|NIL|0+)$/.test(reg);
  function trustedUrl(raw, hosts) {
    try {
      const url = new URL(raw);
      if (url.protocol === "https:" && !url.username && !url.password && hosts.includes(url.host)) return url;
    } catch { /* malformed metadata */ }
    return null;
  }
  // A registration can be reissued to a different airframe. Check the
  // selected flight's model, not just the text before the first dash.
  const commuterNames = {
    C208: /\b(?:C?208B?|(?:GRAND[- _])?CARAVAN)\b/i,
    B190: /\b(?:B190|1900[CD]?)\b/i,
    C402: /\bC?40[12][ABC]?\b/i,
    PC12: /\bPC[- _]?12\b/i,
    DHC6: /\b(?:DHC[- _]?6|TWIN[- _]OTTER)\b/i,
  };
  function photoCompatible(reg, code, name, reported) {
    // N495SA also appears on photos of a former 737. The current C208
    // needs positive evidence even when its flight data is still loading.
    const reused = reg === "N495SA";
    const model = reused && (!code || code === "UNKNOWN") ? "C208" : code;
    if (reused && model !== "C208") return reported ? reported === model : /\b(?:B734|737)\b/i.test(name);
    const pattern = Object.prototype.hasOwnProperty.call(commuterNames, model) && commuterNames[model];
    if (!pattern) return true;
    if (reported) return String(reported).toUpperCase() === model;
    const label = String(name || "").replace(/_/g, " ");
    if (pattern.test(label)) return true;
    if (reused || Object.values(commuterNames).some(other => other.test(label))) return false;
    return !/\b(?:BOEING|AIRBUS|EMBRAER|B?7[0-9]7|A3[0-9]{2})\b/i.test(label);
  }
  function matchedPhoto(photos, reg, tried = new Set(), model = "") {
    if (!validReg(reg) || !Array.isArray(photos)) return null;
    for (const photo of photos) {
      const url = trustedUrl(photo?.link, ["www.planespotters.net"]);
      const slug = url?.pathname.match(/^\/photo\/\d+\/([^/]+)$/)?.[1]?.toUpperCase() || "";
      if (!(slug.startsWith(reg + "-") || slug.startsWith(compact(reg) + "-"))) continue;
      if (!photoCompatible(reg, model, slug)) continue;
      for (const item of [photo.thumbnail_large, photo.thumbnail]) {
        const src = trustedUrl(item?.src, ["t.plnspttrs.net"])?.href;
        if (src && !tried.has(src)) return {photo, src};
      }
    }
    return null;
  }
  function commonsPhoto(pages, reg, model = "") {
    // Only files from the exact registration category with the same identifier
    // in the filename. A text search for B-1885 also returns people born in 1885.
    if (!validReg(reg) || !Array.isArray(pages)) return null;
    const token = new RegExp("(^|[^A-Z0-9])" + reg + "(?=$|[^A-Z0-9])", "i");
    for (const page of pages) {
      const info = page?.imageinfo?.[0], meta = info?.extmetadata;
      if (page?.ns !== 6 || !meta || meta.Restrictions?.value || meta.Attribution?.value ||
          !/^File:.+\.jpe?g$/i.test(page.title) || !token.test(page.title.slice(5))) continue;
      if (!photoCompatible(reg, model, page.title)) continue;
      const link = trustedUrl(info.descriptionurl, ["commons.wikimedia.org"]);
      const src = trustedUrl(info.thumburl, ["thumb.wikimedia.org", "upload.wikimedia.org"]);
      if (!link || !src || !src.pathname.startsWith("/wikipedia/commons/thumb/") ||
          !Number.isInteger(info.thumbwidth) || info.thumbwidth > 640 || info.thumbwidth < 120) continue;
      try {
        const file = page.title.replace(/ /g, "_");
        if (decodeURIComponent(link.pathname) !== "/wiki/" + file ||
            decodeURIComponent(src.pathname.split("/").at(-2)) !== file.slice(5)) continue;
      } catch { continue; }
      const license = trustedUrl(meta.LicenseUrl?.value, ["creativecommons.org"]);
      const kind = license?.pathname.match(/^\/licenses\/(by(?:-sa)?)\/(2\.0|2\.5|3\.0|4\.0)\/?$/);
      const cc0 = /^\/publicdomain\/zero\/1\.0\/?$/.test(license?.pathname);
      if (!kind && !cc0) continue;
      const code = cc0 ? "cc-zero" : "cc-" + kind[1] + "-" + kind[2];
      if (meta.License?.value !== code) continue;
      // Never insert upstream HTML into the page, including author credits.
      const author = String(meta.Artist?.value || "").replace(/<[^>]*>/g,"")
        .replace(/&amp;/g,"&").replace(/&#39;/g,"'").replace(/&quot;/g, '"').trim();
      if (!author || author.length > 64 || /[<>\r\n]/.test(author)) continue;
      const label = cc0 ? "CC0 1.0" : "CC " + kind[1].toUpperCase() + " " + kind[2];
      return {author, label, link:link.href, src:src.href, license:license.href, title:page.title.slice(5)};
    }
    return null;
  }
  function photoLookup(key, url) {
    const hit = photos.get(key);
    if (hit?.until > Date.now()) return hit.data;
    if (photos.size >= 32) photos.delete(photos.keys().next().value);
    const data = fetch(url, {signal: AbortSignal.timeout(7500), credentials: "omit",
      referrerPolicy: "no-referrer"}).then(async r => {
        if (r.ok) return r.json();
        // Both proxies report the original HTTP status without exposing
        // upstream headers. Respect missing images, denials and cooldowns.
        let status = r.status;
        if (status === 502 && key === url) {
          const detail = await r.json().catch(() => null);
          if (detail?.cooldown) return null;
          status = Number(detail?.upstream) || status;
        }
        if (![401, 403, 404, 410, 429].includes(status)) photos.delete(key);
        return null;
      });
    photos.set(key, {data, until: Date.now() + 10 * 60000});
    return data;
  }
  function displayPhoto(box, src, href, credit, fail, rights) {
    if (!box.isConnected) return;
    const a = link("", href);
    const img = el("img");
    img.decoding = "async";
    img.referrerPolicy = "no-referrer";
    img.alt = box.dataset.reg + " 注册号照片";
    img.onerror = () => {
      if (img.isConnected && box.contains(img)) {
        box.dataset.imageError = "1";
        fail();
      }
    };
    a.append(img);
    if (rights) {
      a.title = rights.title;
      const caption = el("small", "lib-license");
      caption.append(link(credit, href), " · ", link(rights.label, rights.license));
      box.replaceChildren(a, caption);
    } else {
      a.append(el("small", "", credit));
      box.replaceChildren(a);
    }
    img.src = src;
  }
  async function commonsFallback(box, reg, fallback) {
    // One additional on-demand metadata query for a flight or a registration.
    // No bulk catalogue scans and no claims about a specific livery.
    if (!box.isConnected || !box.dataset.endpoint) return fallback();
    const category = "Category:" + reg + " (aircraft)";
    const url = new URL("https://commons.wikimedia.org/w/api.php");
    url.search = new URLSearchParams({action:"query", format:"json", formatversion:2, origin:"*", maxlag:5,
      generator:"categorymembers", gcmtype:"file", gcmtitle:category, gcmlimit:4,
      prop:"imageinfo", iiprop:"url|extmetadata", iiurlwidth:500,
      iiextmetadatafilter:"Artist|License|LicenseUrl|Attribution|Restrictions"});
    const key = "commons:" + reg;
    try {
      const result = await photoLookup(key, url.href);
      if (!box.isConnected) return;
      const photo = commonsPhoto(result?.query?.pages, reg, box.dataset.aircraft);
      if (!photo) return fallback();
      displayPhoto(box, photo.src, photo.link, "© " + photo.author + " / Commons", fallback, photo);
    } catch {
      photos.delete(key);
      fallback();
    }
  }
  // Links only. Never mirror third-party photos or substitute a similar aircraft.
  const referencePhotos = new Map([
    ["D2-TFE", [12023247, "Rohan Paliwal"]],
    ["N124GP", [9742623, "JC", "B190"]],
  ]);
  function photoFallback(box, reg) {
    if (!box.isConnected) return;
    const model = box.dataset.aircraft;
    const ref = referencePhotos.get(reg);
    const exact = ref && (!model || !ref[2] || model === ref[2]);
    const serial = reg === "N495SA" && (!model || model === "C208");
    let href = "https://www.jetphotos.com/registration/" + encodeURIComponent(reg);
    if (exact) href = jp(ref[0]);
    if (serial) href = "https://www.jetphotos.com/aircraft/manufacturer/Cessna/serial/208B5942";
    const title = exact ? reg + " 实拍 · JetPhotos ↗" :
      serial ? reg + " · 按序列号查照片 ↗" : "在 JetPhotos 查看 " + reg + " ↗";
    const a = link(title, href);
    if (exact) a.title = "© " + ref[1] + " / JetPhotos";
    if (serial) a.title = "Cessna 208B · 208B5942 · JetPhotos";
    box.replaceChildren(a);
    if (!box.dataset.endpoint || box.dataset.retried) return;
    // One explicit retry after a transient failure. Never re-query a
    // negative/limited metadata response or spin on a missing photo.
    const sources = [box.dataset.endpoint, "db:" + reg, "commons:" + reg];
    if (box.dataset.imageError || sources.some(key => !photos.has(key))) {
      box.append(button("重试加载照片", () => {
        box.dataset.retried = "1";
        box.replaceChildren("加载实拍…");
        return showPhoto(box);
      }, "lib-photo-retry"));
    }
  }
  async function alternatePhoto(box) {
    if (!box.isConnected) return;
    const reg = box.dataset.reg;
    const fallback = () => photoFallback(box, reg);
    const commons = () => commonsFallback(box, reg, fallback);
    try {
      const key = "db:" + reg;
      const data = await photoLookup(key, "https://api.adsbdb.com/v0/aircraft/" + encodeURIComponent(reg));
      if (!box.isConnected) return;
      const aircraft = data?.response?.aircraft;
      if (!aircraft || compact(aircraft.registration) !== compact(reg)) return commons();
      if (!photoCompatible(reg, box.dataset.aircraft, aircraft.type, aircraft.icao_type)) return commons();
      const src = trustedUrl(aircraft.url_photo, ["image.airport-data.com"]);
      if (!src || !/^\/aircraft\/\d+\.jpg$/.test(src.pathname)) return commons();
      displayPhoto(box, src.href, src.href, "机号参考 · Airport-Data.com / ADSBdb", commons);
    } catch {
      photos.delete("db:" + reg);
      commons();
    }
  }
  async function showPhoto(box) {
    const reg = box.dataset.reg;
    const url = box.dataset.endpoint || "https://api.planespotters.net/pub/photos/reg/" + encodeURIComponent(reg);
    try {
      const result = await photoLookup(url, url);
      const tried = new Set();
      const next = () => {
        if (!box.isConnected) return;
        const matched = tried.size < 3 && matchedPhoto(result?.photos, reg, tried, box.dataset.aircraft);
        if (!matched) return alternatePhoto(box);
        const {photo, src} = matched;
        tried.add(src);
        displayPhoto(box, src, photo.link, "机号参考 · © " + photo.photographer + " / Planespotters.net", next);
      };
      next();
    } catch {
      photos.delete(url);
      alternatePhoto(box);
    }
  }
  const observer = typeof IntersectionObserver === "undefined" ? null :
    new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) {
        observer.unobserve(entry.target);
        showPhoto(entry.target);
      }
    });
  let aircraftRef = {};
  function variant(code, reg, day) {
    const meta = aircraftRef[code];
    if (!meta?.variants || typeof reg !== "string" || typeof day !== "string" ||
        !/^\d{4}-\d\d-\d\d$/.test(day) || day < meta.variants_since) return "";
    const key = registration(reg);
    if (!key) return "";
    for (const [name, tails] of Object.entries(meta.variants)) {
      if (Array.isArray(tails) && tails.includes(key)) return name;
    }
    return "";
  }
  const model = (code, reg, day) => variant(code, reg, day) || aircraftRef[code]?.short ||
    (code && code !== "UNKNOWN" ? code : "机型待核实");
  const setModels = ref => { aircraftRef = ref || {}; };

  // The flight number may cover several legs. Never substitute another
  // leg, a demonstration row, an older aircraft or the statistical mode.
  function todayRecord(rows, origin, destination, now = Date.now()) {
    const day = new Date(now + 8 * 3600000).toISOString().slice(0, 10);
    const matches = rows.filter(r => r.flight_date === day && r.source !== "demo" &&
      (!origin || r.origin === origin) && (!destination || r.destination === destination));
    const valid = matches.filter(r => validReg(r.registration));
    const ids = new Set(valid.map(r => compact(r.registration)));
    const types = new Set(matches.map(r => r.actual_aircraft).filter(code => code && code !== "UNKNOWN"));
    const message = ids.size > 1 ? "多个机号待核实" : !matches.length ? "今日暂未采集到" : "机号待补充";
    return {day, row: ids.size === 1 ? valid[0] : null, message, code: types.size === 1 ? [...types][0] : ""};
  }
  // Keep one visible photo per lookup. Historical flights and the aircraft
  // tab share the same short-lived metadata cache, including regional types.
  const photoObservers = new Map();
  function mountPhoto(box, raw, base = "", slot = "registration", model = "") {
    photoObservers.get(slot)?.disconnect();
    const reg = registration(raw);
    if (!box || !validReg(reg)) return;
    const photo = el("div", "lib-photo today-photo", "加载实拍…");
    photo.dataset.reg = reg;
    if (model) photo.dataset.aircraft = model;
    photo.dataset.endpoint = base + "/api/aircraft/" + encodeURIComponent(reg) + "/photo";
    box.append(photo);
    if (typeof IntersectionObserver === "undefined") return showPhoto(photo);
    const view = new IntersectionObserver(entries => {
      if (photo.isConnected && entries.some(entry => entry.isIntersecting)) {
        view.disconnect();
        showPhoto(photo);
      }
    });
    photoObservers.set(slot,view);
    view.observe(photo);
  }
  function renderToday(box, rows, origin, destination, base = "", selected, arrival, departure, cancellation) {
    photoObservers.get("flight")?.disconnect();
    const today = new Date(Date.now() + 28800000).toISOString().slice(0, 10);
    const {day, row, message, code} = todayRecord(rows, origin, destination,
      selected ? Date.parse(selected) : Date.now());
    const details = el("div", "today-info");
    details.append(el("small", "", (day === today ? "今日执飞" : "历史执飞") + " · " + day.slice(5).replace("-", "/") + " 北京时间"));
    box.replaceChildren(details);
    const same = item => item && item[0] === day && item[1] === origin && item[2] === destination;
    const landed = same(arrival);
    const tookOff = !landed && day === today && same(departure);
    function clocks() {
      if (landed) details.append(el("span", "today-clock", "实际起飞 " + arrival[3] + " · 到达 " + arrival[4]));
      if (tookOff) details.append(el("span", "today-clock", "实际起飞 " + departure[3] + " · " + departure[4] + " 核查"),
        el("small", "", "航司尚未确认到达"));
    }
    if (day === today && same(cancellation) && !landed && !tookOff && !row && !code) {
      details.append(el("strong", "", "航司已报取消"),
        el("span", "today-clock", "原计划 " + cancellation[3] + " 起飞 · " + cancellation[4] + " 核查"),
        el("small", "", "以航司最新通知为准"));
      return;
    }
    if ((landed || tookOff) && !row && !code) {
      details.append(el("strong", "", landed ? "已落地 · 机型待核" : "已起飞 · 机型待核"));
      clocks();
      return;
    }
    if (!row) {
      const radar = document.createElement("ap-icon");
      radar.setAttribute("name", "radar");
      box.append(radar);
      if (code) details.append(el("strong", "", model(code)));
      clocks();
      details.append(el("span", "", day === today ? message : message.replace("今日暂未","当日未")));
      return;
    }
    const reg = registration(row.registration);
    const jump = button(reg, () => onReg(reg, code), "today-reg mono");
    jump.title = "查看 " + reg + " 的执飞记录";
    const aircraft = el("strong", "", model(code, reg, day));
    aircraft.title = code;
    details.append(jump, aircraft);
    if (code) details.append(el("small", "today-type", [aircraftRef[code]?.series, code].filter(Boolean).join(" · ")));
    clocks();
    details.append(el("small", "", "同机照片，拍摄日期可能不同"));
    return mountPhoto(box, reg, base, "flight", code);
  }

  const states = {
    active: "现役 · 资料标注", paired: "推定现役", listed: "在册待核实", unknown: "待核实",
    changed: "已换装", retired: "已退役", history: "历史记录"
  };
  const chinaWiki = {CA:"中国国际航空", MU:"中国东方航空", CZ:"中国南方航空"};
  const former = s => ["history", "retired", "changed"].includes(s);
  const jp = id => "https://www.jetphotos.com/photo/" + id;
  const commons = file => "https://commons.wikimedia.org/wiki/File:" + encodeURIComponent(file);
  function status(reg) {
    const value = catalog.status?.[reg] || "unknown";
    const age = Date.now() - Date.parse(catalog.checked);
    return !former(value) && (!Number.isFinite(age) || age > 7 * 86400000) ? "unknown" : value;
  }
  // Group equivalent variants without rewriting the source or losing its subtype.
  function archiveModel(raw) {
    return raw.replace(/^Airbus (A319|A320|A321)(?:-[12]\d\d)?$/, "Airbus $1ceo")
      .replace(/^Airbus (A319|A320|A321)-[12]\d\dN[XY]?$/, "Airbus $1neo")
      .replace(/^Boeing 737-(7|8|9|10)$/, "Boeing 737 MAX $1")
      .replace(/^Boeing 737-([78])\d[A-Z]$/, "Boeing 737-$100");
  }
  function card([model, reg, paint], airline) {
    const item = el("article", "lib-plane");
    const state = status(reg);
    const id = catalog.photos[reg], file = catalog.commons?.[reg];
    const photo = el("div", "lib-photo");
    if (former(state)) {
      // A current registration thumbnail is unsafe for a retired or repainted plane.
      photo.append(id || file ? link("查看历史彩绘实拍 ↗", id ? jp(id) : commons(file)) :
        el("small", "", "历史涂装 · 暂缺对应实拍"));
    } else {
      photo.textContent = reg;
      photo.dataset.reg = reg;
      photo.dataset.aircraft = model;
      if (observer) observer.observe(photo);
      else photo.append(button("加载照片", () => showPhoto(photo)));
    }
    const head = el("div", "lib-line");
    const type = el("small", "", archiveModel(model));
    type.title = model;
    head.append(button(reg, () => onReg(reg), "lib-reg mono"), type);
    const evidence = el("div", "lib-line lib-evidence");
    evidence.append(el("span", "lib-state " + state, states[state]));
    const wiki = chinaWiki[airline.code];
    if (wiki && (catalog.wiki?.[reg] || catalog.fixed?.[reg])) {
      evidence.append(link("涂装资料 ↗", "https://zh.wikipedia.org/wiki/" + encodeURIComponent(wiki)));
    } else if (state === "paired") {
      evidence.append(link("第二名录 ↗", "https://spotterlog.ch/special"));
    }
    const actions = el("div", "lib-line");
    actions.append(button("执飞记录", () => onReg(reg)),
      link("JetPhotos ↗", "https://www.jetphotos.com/registration/" + encodeURIComponent(reg)));
    if (id) actions.append(link("彩绘实拍 ↗", jp(id)));
    if (file) actions.append(link("共享资源 ↗", commons(file)));
    item.append(photo, head, evidence, el("strong", "lib-paint", paint.replace(/ · 历史$/, "")));
    const candidate = catalog.conflicts?.[reg];
    if (candidate) item.append(el("small", "lib-paint", "名录变更待核对 · " + candidate.join(" / ")));
    for (const past of catalog.past?.[reg] || []) {
      const line = el("div", "lib-past");
      line.append(el("span", "", "曾用 · " + past.title));
      if (past.photo || past.file) line.append(link("旧装实拍 ↗", past.photo ? jp(past.photo) : commons(past.file)));
      if (past.url.startsWith("https://")) line.append(link("依据 ↗", past.url));
      item.append(line);
    }
    item.append(actions);
    return item;
  }
  function logo(a, compact = false) {
    const icon = el("span", "lib-logo", compact ? "" : a.code || a.name.slice(0, 2).toUpperCase());
    const urls = [];
    if (a.code) urls.push("https://images.kiwi.com/airlines/64x64/" + a.code + ".png");
    if (a.name === "COMAC Express") urls.push("https://www.comac.cc/favicon.ico");
    if (a.name === "KaiserAir") urls.push("https://www.kaiserair.com/favicon.ico");
    if (a.icao) {
      urls.push("https://raw.githubusercontent.com/Jxck-S/airline-logos/master/flightaware_logos/" + a.icao + ".png");
      urls.push("https://www.flightaware.com/images/airline_logos/90p/" + a.icao + ".png");
    }
    if (a.code || a.icao) urls.push("https://soaringsymbols.org/api/airlines/" + (a.icao || a.code) + "/icon.png");
    if (urls.length) {
      const img = el("img");
      img.loading = "lazy";
      img.alt = "";
      img.referrerPolicy = "no-referrer";
      img.onerror = () => {
        if (urls.length) img.src = urls.shift();
        else if (compact) icon.remove();
        else img.remove();
      };
      img.src = urls.shift();
      icon.append(img);
    }
    return icon;
  }
  function addFlightLogo(number, iata, icao) {
    const code = /^[A-Z0-9]{2}$/.test(iata) ? iata : "";
    const operator = /^[A-Z]{3}$/.test(icao) ? icao : "";
    if (!code && !operator) return;
    const icon = logo({code, icao: operator}, true);
    icon.setAttribute("aria-hidden", "true");
    number.classList.add("flight-with-logo");
    number.prepend(icon);
  }
  function addFlightLogos(root, flights, icaoByCode = {}) {
    const carriers = new Map();
    for (const flight of flights) {
      const iata = flight.airline?.iata || flight.airline_iata;
      const icao = flight.airline?.icao || icaoByCode[iata] ||
        flight.callsign?.match(/^([A-Z]{3})\d/)?.[1];
      if (iata || icao) carriers.set(flight.flight_no, {iata, icao});
    }
    function decorate(number) {
      const carrier = carriers.get(number.textContent.trim());
      if (carrier) addFlightLogo(number, carrier.iata, carrier.icao);
    }
    root.querySelectorAll("[data-jump-flight], [data-jump-fn], .award-grid .kpi-value").forEach(decorate);
    return decorate;
  }
  function draw() {
    const root = byId("panel-liveries");
    root.innerHTML = `
      <div class="card lib-intro">
        <div class="lib-line"><h2>彩绘机档案</h2><strong id="libCount" aria-live="polite"></strong></div>
        <div class="lib-filters">
          <input id="libQuery" type="search" autocomplete="off" aria-label="搜索彩绘机" placeholder="航司、机型、注册号或主题，如 东航 / B-5976"/>
          <select id="libScope" aria-label="涂装范围"><option value="">全部状态</option>
            <option value="active">现役 · 资料标注</option><option value="paired">推定现役</option>
            <option value="pending">待核实（含单一名录）</option><option value="history">全部历史（含曾用涂装）</option>
            <option value="changed">已换装</option><option value="retired">已退役</option>
            <option value="photo">有彩绘实拍</option><option value="paint">排除标注为贴纸的记录</option></select>
        </div>
        <small id="libSource"></small>
      </div>
      <div class="lib-layout">
        <div id="libAirlines" class="card" aria-label="航空公司"></div>
        <div id="libFleet" class="card"></div>
      </div>`;
    byId("libSource").append(link("Airport Webcams 名录 ↗", catalog.source),
      " · " + catalog.updated + "　最近检查 " + (catalog.checked || "未知") +
      "。现役以涂装资料和名录相符为准。推定现役需两份名录相符且近 30 天有同航司机号记录。机号参考图可能是其他时期的涂装。");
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
        const name = archiveModel(row[0]);
        if (!types.has(name)) types.set(name, []);
        types.get(name).push(row);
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
        grid.append(...rows.map(row => card(row, a)));
        fleet.append(el("h4", "", type + " · " + rows.length + " 架"), grid);
      }
    }
    function filter() {
      const terms = query.value.trim().split(/\s+/).map(compact);
      const matches = [];
      let count = 0;
      for (const a of catalog.airlines) {
        const prefix = compact([a.name, a.zh, a.code, a.icao].join("/"));
        const planes = a.planes.filter(row => {
          const reg = row[1], state = status(reg), past = catalog.past?.[reg] || [];
          if (["active","paired","retired"].includes(scope.value) && scope.value !== state) return false;
          if (scope.value === "changed" && state !== "changed" && !past.length) return false;
          if (scope.value === "pending" && !["listed","unknown"].includes(state)) return false;
          if (scope.value === "photo" && !catalog.photos[reg] && !catalog.commons?.[reg] &&
              !past.some(p => p.photo || p.file)) return false;
          if (scope.value === "paint" && row[2].includes("贴纸")) return false;
          if (scope.value === "history" && !former(state) && !past.length) return false;
          const text = prefix + "/" + compact([...row, archiveModel(row[0]), catalog.wiki?.[reg]?.[0], ...past.map(p => p.title)].join("/"));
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
    if (loading || (catalog && Date.now() - lastCheck < 600000)) return;
    loading = true;
    const root = byId("panel-liveries");
    if (!catalog) root.textContent = "正在加载彩绘机档案…";
    try {
      const response = await fetch(catalogUrl, {cache:"no-cache"});
      if (!response.ok) throw new Error();
      const next = await response.json();
      lastCheck = Date.now();
      if (catalog && catalog.checked === next.checked) return;
      catalog = next;
      draw();
    } catch {
      if (!catalog) root.replaceChildren(button("档案加载失败，点击重试", open));
    } finally {
      loading = false;
    }
  }
  function westernBrief(summary) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(summary?.day)) return "";
    const {CZ, TV} = summary;
    const valid = row => row && [row.checked,row.directions,row.failed,row.arrivals,row.identified]
      .every(v => Number.isSafeInteger(v) && v >= 0) && row.directions > 0
      && row.checked <= row.directions && row.failed <= row.directions && row.identified <= row.arrivals;
    if (!valid(CZ) || !valid(TV)) return "";
    const sc = summary["3U"];
    const sichuan = valid(sc) ? "川航另查 " + sc.checked + "/" + sc.directions + " 个方向"
      + (sc.failed ? "，" + sc.failed + " 个方向待重试" : "")
      + "，确认到达 " + sc.arrivals + " 个航段，机型已核实 " + sc.identified + " 个。" : "";
    const total = CZ.arrivals + TV.arrivals, known = CZ.identified + TV.identified;
    const failed = CZ.failed + TV.failed;
    return summary.day.slice(5) + " 西部跟踪 · 已查南航 " + CZ.checked + "/" + CZ.directions
      + "、藏航 " + TV.checked + "/" + TV.directions + " 个方向"
      + (failed ? "，" + failed + " 个方向待重试" : "") + "。"
      + (total ? "航司已确认到达 " + total + " 个航段，机型已核实 " + known + " 个，待核 " + (total-known) + " 个。"
        : "暂未收到实际到达记录。") + sichuan;
  }

  function equipmentLabel(flight) {
    const key = String(flight || "").trim().toUpperCase();
    const airline = /^(?:CZ|CSN)\d{3,4}$/.test(key) ? "南航"
      : /^(?:TV|TBA)\d{3,4}$/.test(key) ? "藏航" : "航司";
    return airline + " + Trip.com";
  }

  return {init, remember, open, favoriteButton, latest: () => recent[0], setModels, model, variant, renderToday, todayRecord, westernBrief, equipmentLabel,
    registration, mountPhoto, matchedPhoto, commonsPhoto, addFlightLogo, addFlightLogos};
})();
