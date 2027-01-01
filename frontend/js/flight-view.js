// Flight result header and calendar shared by the local and static clients.
window.AeroView = (() => {
  const paths = {
    plane: "M2 13l8-4 1-6q1-2 2 0l1 6 8 4v2l-8-2-1 6 3 2v1l-4-1-4 1v-1l3-2-1-6-8 2z",
    route: "M7 5a2 2 0 1 1-4 0 2 2 0 1 1 4 0M7 5h10a3.5 3.5 0 0 1 0 7H7a3.5 3.5 0 0 0 0 7h14m-3-3 3 3-3 3",
    search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
    paint: "M16 3l5 5-10 10-5-5zM7 14C2 14 5 20 2 21c7 0 8-1 8-4",
    radar: "M21 12a9 9 0 1 1-9-9M17 12a5 5 0 1 1-5-5M12 12l8-8",
    bookmark: "M6 3h12a1 1 0 0 1 1 1v17l-7-5-7 5V4a1 1 0 0 1 1-1z",
    star: "M12 2l3 7 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z",
    dots: "M10 3v3a5 5 0 0 0 5 5h3-3a5 5 0 0 0-5 5v4-4a5 5 0 0 0-5-5H2h3a5 5 0 0 0 5-5zM19 2v6m-3-3h6M19 16v5m-2.5-2.5h5",
    cloud: "M7 19a5 5 0 0 1-1-10 7 7 0 0 1 13 2 4 4 0 0 1-1 8z",
    sync: "M4 10a8 8 0 0 1 14-3l2 2V4m0 5h-5M20 14a8 8 0 0 1-14 3l-2-2v5m0-5h5",
    user: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21v-2a8 6 0 0 1 16 0v2",
    sun: "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2",
    moon: "M20 15A9 9 0 0 1 9 3a9.5 9.5 0 1 0 11 12Z",
    calendar: "M3 5h18v16H3zM7 2v6m10-6v6M3 11h18M7 16h2m5 0h3",
    chart: "M3 3v18h18M8 16v-5m5 5V6m5 10V9",
    ring: "M10 3a9 9 0 1 0 11 11H10zM14 2v8h8a9 9 0 0 0-8-8",
    save: "M4 3h13l4 4v14H3V3zM7 3v6h9V3M7 21v-8h10v8",
    settings: "M3 6h6m4 0h8M3 12h11m4 0h3M3 18h3m4 0h11M9 4v4h4V4zM14 10v4h4v-4zM6 16v4h4v-4z",
    arrow: "M4 12h16m-6-6 6 6-6 6",
    cup: "M7 3h10v6a5 5 0 1 1-10 0zM7 5H3v2q0 5 5 5m9-7h4v2q0 5-5 5M12 14v6m-4 1h8",
    alert: "M12 3 2 21h20zM12 9v5m0 3v.2",
    box: "M3 4h18v16H3zM7 8h9M7 12h6M7 16h8"
  };
  customElements.define("ap-icon", class extends HTMLElement {
    connectedCallback() {
      if (this.firstChild) return;
      this.setAttribute("aria-hidden", "true");
      this.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="' + (paths[this.getAttribute("name")] || paths.box) + '"/></svg>';
    }
  });
  const dayAt = offset => new Date(Date.now() + 28800000 + offset * 86400000).toISOString().slice(0, 10);
  const legKey = r => [r.origin || "", r.destination || ""].join("|");
  const leg = r => ({origin:r.origin || "", destination:r.destination || ""});
  function choose(rows, requested) {
    const groups = new Map();
    for (const row of rows) {
      const key = legKey(row);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    }
    const legs = Array.from(groups.values(), group => ({
      ...leg(group[0]), latest:group[0].flight_date, count:group.length
    })).sort((a,b) => Number(!!(b.origin && b.destination)) - Number(!!(a.origin && a.destination))
      || b.latest.localeCompare(a.latest) || b.count-a.count || legKey(a).localeCompare(legKey(b)));
    return {legs, rows:legs.length ? groups.get(legKey(requested || legs[0])) || [] : []};
  }
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function control(text, label, fn) {
    const b = el("button", "", text);
    b.type = "button";
    b.title = label;
    b.setAttribute("aria-label", label);
    b.onclick = fn;
    return b;
  }
  const airlineColors = {"3U":"#df384b", CA:"#e33841", MU:"#2466d0", CZ:"#008ec9", MF:"#2679d2",
    HU:"#d63142", HO:"#a05e39", ZH:"#e25137", SC:"#2866be", "9C":"#4a981f", CX:"#008379"};
  function movements(items, days, selected = null) {
    const earliest = dayAt(1-days), last = dayAt(0);
    return (Array.isArray(items) ? items : []).filter(item =>
      Array.isArray(item) && item.length === 5 && item.every(value => typeof value === "string") &&
      (!selected || (item[1] === selected.origin && item[2] === selected.destination)) &&
      item[0] >= earliest && item[0] <= last).sort((a,b) => b[0].localeCompare(a[0]) || a[3].localeCompare(b[3]));
  }
  function landingClocks(d, pending, records) {
    // One analytics row per day. A separate early connection must never
    // supply the clocks for the aircraft on the regular evening flight.
    const match = r => r[1] === d.origin && r[2] === d.destination;
    const timed = new Map(movements(d.landingTimes, d.days).filter(match).map(r => [r[0], r]));
    const extra = new Map();
    for (const r of pending.filter(match).reverse()) {
      const day = r[0];
      const primary = timed.get(day);
      if (!primary && !records.has(day)) timed.set(day, r);
      else if (r[3] < "06:00" && (!primary || primary[3] >= "18:00")) extra.set(day, r);
    }
    return {timed, extra};
  }
  function boardReports(items, selected, now, cancelled) {
    const bjt = new Date(now + 28800000);
    const day = bjt.toISOString().slice(0,10);
    const yesterday = new Date(+bjt - 86400000).toISOString().slice(0,10);
    const minute = bjt.getUTCHours()*60 + bjt.getUTCMinutes();
    const clock = value => /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)
      ? Number(value.slice(0,2))*60 + Number(value.slice(3)) : NaN;
    return (Array.isArray(items) ? items : []).filter(row => {
      if (!Array.isArray(row) || row.length !== 5 || !row.every(v => typeof v === "string")) return false;
      const [date, a, b, event, checked] = row;
      const stamp = clock(checked);
      const when = clock(event);
      // Both clocks belong to the original service day. Only an actual
      // takeoff can carry over, and its six-hour limit does not reset.
      const elapsed = date === day ? minute : !cancelled && date === yesterday ? minute + 1440 : NaN;
      return a !== b && /^[A-Z]{3}$/.test(a) && /^[A-Z]{3}$/.test(b)
        && (!selected || (a === selected.origin && b === selected.destination))
        && Number.isFinite(when) && stamp <= elapsed
        && (cancelled ? elapsed - stamp < 360 : when <= stamp && elapsed - when < 360);
    });
  }
  function departures(items, selected = null, now = Date.now()) {
    return boardReports(items, selected, now, false);
  }
  function cancellations(items, selected = null, now = Date.now()) {
    return boardReports(items, selected, now, true);
  }
  function cancellationList(rows) {
    const panel = el("div", "av-takeaway av-departures");
    panel.append(el("strong", "", "今日航司报取消 · 以航司最新通知为准"));
    for (const [, a, b, scheduled, checked] of rows) {
      panel.append(el("span", "", a+" → "+b+"　原计划 "+scheduled+" 起飞 · "+checked+" 核查（北京时间）"));
    }
    return panel;
  }
  function departureList(rows) {
    const panel = el("div", "av-takeaway av-departures");
    panel.append(el("strong", "", "航司已报起飞 · 到达待确认"));
    for (const [date, a, b, off, checked] of rows) {
      panel.append(el("span", "", date.slice(5).replace("-","/")+"　"+a+" → "+b+"　"+off+" 起飞 · "+checked+" 核查（北京时间）"));
    }
    return panel;
  }
  function routeMovements(mapping, days, matches) {
    const rows = [];
    for (const [fn, items] of Object.entries(mapping || {})) {
      for (const [day, origin, destination, off, on] of movements(items, days)) {
        if (matches(origin, destination)) rows.push({fn, day, origin, destination, off, on});
      }
    }
    return rows.sort((a,b) => b.day.localeCompare(a.day) || a.off.localeCompare(b.off)
      || a.fn.localeCompare(b.fn) || a.origin.localeCompare(b.origin));
  }

  function comparison(context, fn, day, from, to) {
    const sample = context?.[[fn, day, from, to].join("/")];
    if (!fn.startsWith("CZ") || !Array.isArray(sample) || sample.length !== 4) return "";
    const [code, model, legs, tails] = sample;
    if (!/^73[A-Z0-9]$/.test(code) || !/^[A-Z][A-Z0-9]{2,3}$/.test(model)
        || !Number.isSafeInteger(legs) || !Number.isSafeInteger(tails)
        || legs < 25 || tails < 8 || tails > legs) return "";
    return "本班机型待核 · 前后 7 天内，南航同代码 " + code + " 已核实的 " + legs
      + " 个航段（" + tails + " 架飞机）均为 " + AeroLibrary.model(model);
  }

  function routeArrivals(root, rows, only, show, operators = {}, context) {
    if (!rows.length) return;
    const panel = el("details", "av-board");
    panel.open = only;
    const header = el("summary", "");
    const total = new Set(rows.map(r => r.fn)).size;
    header.append(el("strong", "", "已落地 · 机型待核"),
      el("span", "", total + " 个航班号 · " + rows.length + " 个航段"));
    const note = el("p", "av-note", "航司公布的实际起降时间（北京时间）。机型核实前不参与排行。");
    const list = el("div", "av-board-list");
    for (const row of rows) {
      const route = row.origin + " → " + row.destination;
      const jump = control("", "查看 " + row.fn + " " + route + " 的执飞记录", () => show(row.fn, leg(row)));
      jump.className = "av-board-row mono";
      const number = el("strong", "", row.fn);
      const code = row.fn.slice(0, 2);
      AeroLibrary.addFlightLogo(number, code, operators[code]);
      const time = el("time", "", row.day);
      time.dateTime = row.day;
      const clock = row.off + " – " + row.on;
      jump.append(number, el("span", "", route), time, el("span", "", clock));
      const info = comparison(context, row.fn, row.day, row.origin, row.destination);
      if (info) jump.append(el("small", "av-cz-context", info));
      jump.setAttribute("aria-label", [row.fn,route,row.day,clock,info,"查看执飞记录"].filter(Boolean).join(" "));
      list.append(jump);
    }
    panel.append(header, note, list);
    root.prepend(panel);
  }

  function arrivalList(fn, items, open = false, context) {
    const panel = el("details", "av-arrivals");
    panel.open = open;
    panel.append(el("summary", "", "已落地 · 机型待核 " + items.length + " 个航段"));
    const list = el("div", "av-arrival-list");
    for (const [date, from, to, dep, arr] of items) {
      const line = el("div","av-arrival mono");
      line.append(el("time","",date),el("b","",from+" → "+to),el("span","",dep+" – "+arr));
      const info = comparison(context, fn, date, from, to);
      if (info) line.append(el("small", "av-cz-context", info));
      list.append(line);
    }
    panel.append(list, el("p","av-note",fn+" · 航司公布的实际起降时间（北京时间）。机型核实前不计入统计和评分。"));
    return panel;
  }
  function arrivalsOnly(root, fn, items, name, icao, context, takeoffs = [], cancelled = []) {
    const hero = el("section","card av-hero");
    const head = el("div","av-head");
    const number = el("span","flight-code-big flight-big mono",fn);
    AeroLibrary.addFlightLogo(number, fn.slice(0,2), icao);
    head.append(number,el("strong","av-airline",name || ""));
    hero.append(head);
    if (takeoffs.length) hero.append(departureList(takeoffs));
    if (cancelled.length) hero.append(cancellationList(cancelled));
    if (items.length) hero.append(arrivalList(fn,items,true,context));
    root.replaceChildren(hero);
  }
  // Keep only the visible calendar's navigation, never its aircraft data.
  const calendars = new WeakMap();
  function calendarState(root, d, today = dayAt(0)) {
    const scope = d.fn + "|" + legKey(d);
    const last = calendars.get(root);
    const next = {scope, today, selected:today, offset:0};
    if (!d.resetCalendar && last?.scope === scope) {
      const age = (Date.parse(today) - Date.parse(last.selected)) / 86400000;
      if (last.selected !== last.today && age >= 0 && age < d.days) {
        next.selected = last.selected;
        next.offset = Math.floor(age / 7) * 7;
      }
      if (last.today === today && last.offset < d.days &&
          (last.selected === last.today || next.selected === last.selected)) {
        next.offset = last.offset;
      }
    }
    calendars.set(root, next);
    return next;
  }
  function mount(root, d, onLeg) {
    const hero = root.querySelector(".av-hero");
    const color = airlineColors[d.iata];
    if (color) hero.style.setProperty("--carrier", color);
    const head = el("div", "av-head");
    const number = el("span", "flight-code-big flight-big mono", d.fn);
    AeroLibrary.addFlightLogo(number,d.iata,d.icao);
    head.append(number, el("strong","av-airline",d.name), AeroLibrary.favoriteButton(d));
    if (d.legs.length > 1) {
      const tabs = el("div", "av-legs");
      tabs.setAttribute("aria-label","切换航段");
      for (const option of d.legs) {
        const name = option.origin && option.destination
          ? option.origin + " → " + option.destination : "航段待核";
        const b = control(name, name + " · " + option.count + " 条记录", () => onLeg(leg(option)));
        b.setAttribute("aria-pressed",String(legKey(option) === legKey(d)));
        tabs.append(b);
      }
      head.append(tabs);
    }
    const route = el("div","av-route");
    function airport(code,name) {
      const item = el("div","");
      item.append(el("b","mono",code || "—"),el("span","",code && name !== code ? name : code ? "机场" : "待补充"));
      return item;
    }
    const arc = el("div","av-arc");
    arc.innerHTML = '<svg viewBox="0 0 200 54" aria-hidden="true" fill="currentColor"><path d="M6 44Q100 -16 194 44" stroke="currentColor" stroke-width="1.8" stroke-dasharray="4 5" fill="none"/><circle cx="6" cy="44" r="3.5"/><circle cx="194" cy="44" r="3.5"/><path d="M82 9L86 9 91 12 100 12 93 1 97 1 109 12Q123 12 123 15Q123 18 109 18L97 29 93 29 100 18 91 18 86 21 82 21 86 15Z"/></svg>';
    const pending = !d.origin || !d.destination;
    if (pending) route.append(el("strong", "", "航段待核实"));
    else route.append(airport(d.origin,d.from),arc,airport(d.destination,d.to));
    const info = hero.querySelector(".av-flight");
    info.prepend(route);
    const meta = el("div","av-meta");
    meta.append(el("span","",d.source),el("span","mono",d.rows.at(-1).flight_date+" — "+d.rows[0].flight_date));
    info.append(meta);
    if (d.rows.some(r => ["adsb_lol","adsb_fi","airplanes_live","opensky","adsb_trace"].includes(r.source)
        && (d.publicSnapshot || r.status === "observed"))) {
      info.append(el("p", "muted text-xs mt-8",
        "含 ADS-B 空中观测，按北京时间归档。航段按呼号、位置与航向匹配，未核实落地。执飞编号可能与客票航班号不同。"));
    }
    hero.prepend(head);
    const active = head.querySelector('[aria-pressed="true"]');
    if (active) active.parentNode.scrollLeft = active.offsetLeft - 10;
    const calendar = el("div","av-calendar");
    const strip = el("div","av-strip");
    const title = el("div","av-calendar-head");
    const period = el("strong","");
    const cursor = calendarState(root, d);
    let {offset, selected} = cursor;
    const prev = control("‹","前七天",()=>{offset+=7; draw();});
    const next = control("›","后七天",()=>{offset-=7; draw();});
    const today = control("今天","回到今天",()=>{offset=0; selected=dayAt(0); draw(); photo();});
    title.append(el("b","","执飞日历"),period,prev,today,next);
    const box = hero.querySelector(".today-plane");
    const arrivals = movements(d.awaiting, d.days);
    const records = new Map(d.rows.map(r=>[r.flight_date,r]));
    const {timed, extra} = landingClocks(d, arrivals, records);
    const second = el("div", "av-takeaway av-connection");
    const takeoffs = departures(d.departures);
    const matches = item => item[1] === d.origin && item[2] === d.destination;
    const takeoffOn = date => departures(takeoffs).find(item => item[0] === date && matches(item));
    const cancelled = cancellations(d.cancellations);
    const notice = () => cancellations(cancelled).find(matches);
    function photo() {
      cursor.selected = selected;
      AeroLibrary.renderToday(box,d.rows,d.origin,d.destination,d.base,selected,timed.get(selected),takeoffOn(selected),notice());
      const early = extra.get(selected);
      second.remove();
      if (early) {
        const [, a, b, off, on] = early;
        second.replaceChildren(el("strong", "", "同日另有凌晨航段 · 机型待核"),
          el("span", "", a+" → "+b+"　实际起飞 "+off+" · 到达 "+on+"（北京时间）"));
        calendar.after(second);
      }
    }
    function draw() {
      cursor.offset = offset;
      prev.disabled = offset+7 >= d.days;
      next.disabled = !offset;
      const start = Math.min(d.days-1,offset+6);
      period.textContent = dayAt(-start).slice(5).replace("-","/")+" – "+dayAt(-offset).slice(5).replace("-","/");
      strip.replaceChildren();
      const cancellation = notice();
      for (let i=start;i>=offset;i--) {
        const date = dayAt(-i), r = records.get(date);
        const arrived = !r && timed.has(date);
        const departed = !r && !arrived && !!takeoffOn(date);
        const revoked = !r && !arrived && !departed && cancellation?.[0] === date;
        const type = r ? AeroLibrary.model(r.actual_aircraft) : arrived ? "机型待核" :
          departed ? "到达待确认" : revoked ? "航司已报取消" : "未采集";
        const b = control("", date+" · "+type+(r?.registration ? " · "+r.registration : ""), ()=>{
          selected=date;
          strip.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed","false");
          b.setAttribute("aria-pressed","true");
          photo();
        });
        b.className = arrived || departed || revoked ? "unknown" : !r ? "absent" : r.source === "demo" ? "demo" : r.actual_aircraft === "UNKNOWN" ? "unknown" : r.is_widebody ? "wide" : "narrow";
        b.dataset.day = date;
        b.setAttribute("aria-pressed", String(date===selected));
        const weekday = "日一二三四五六"[new Date(date).getUTCDay()];
        b.append(el("span","",i ? date.slice(8)+" 周"+weekday : "今天"),el("i",""),
          el("strong","mono",r ? r.actual_aircraft === "UNKNOWN" ? "待核" : r.actual_aircraft : arrived ? "落地" : departed ? "起飞" : revoked ? "取消" : "—"),
          el("small","",r?.source==="demo" ? "示例" : type));
        strip.append(b);
      }
    }
    calendar.append(title,strip);
    const takeaway = el("div","av-takeaway");
    box.setAttribute("aria-live","polite");
    const level = d.sample<7 ? "样本不足" : d.sample<14 ? "初步参考" : "样本较多";
    takeaway.append(el("strong",d.sample<14 ? "limited" : "",level+" · "+d.sample+" 天"),
      el("span","",d.sample ? "近 "+d.days+" 天，"+d.model+" 占已知机型的 "+d.ratio+"%，宽体率 "+d.wb+"%。" : "本航段暂无可核实机型。"));
    const note = el("div","av-note",pending
      ? "已识别执飞飞机，起降机场尚未核实。这些观测不计入航线对比和稳定度评分。"
      : "空白表示未采集，不代表停飞。"+(d.sample<7 ? "至少 7 个有效日期才评分。" : "稳定度描述已记录的机型一致性。"));
    hero.append(calendar,takeaway,note);
    const others = takeoffs.filter(item => item[0] !== dayAt(0) || !matches(item));
    if (others.length) hero.append(departureList(others));
    const otherCancellations = cancelled.filter(item => !matches(item));
    if (otherCancellations.length) hero.append(cancellationList(otherCancellations));
    if (arrivals.length) hero.append(arrivalList(d.fn,arrivals,false,d.czContext));
    draw();
    photo();
  }
  return {mount,choose,dayAt,leg,legKey,movements,departures,cancellations,arrivalsOnly,routeMovements,routeArrivals,calendarState,landingClocks};
})();
