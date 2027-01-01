import assert from "node:assert/strict";
import test from "node:test";
import vm from "node:vm";
import {readFileSync} from "node:fs";
import worker from "../cloud_auth_worker/src/index.js";

const context = {window: {}, URL, document: {currentScript: {src: "https://example.org/js/library.js"}}};
vm.runInNewContext(readFileSync(new URL("../frontend/js/library.js", import.meta.url), "utf8"), context);
const {todayRecord} = context.window.AeroLibrary;

test("equipment evidence identifies the carrier by IATA or ICAO flight number", () => {
  const {equipmentLabel} = context.window.AeroLibrary;
  for (const n of ["CZ6811", "csn6811"]) assert.equal(equipmentLabel(n), "南航 + Trip.com");
  for (const n of ["TV9824", " TBA9824 "]) assert.equal(equipmentLabel(n), "藏航 + Trip.com");
  for (const n of [null, "3U6352", "TBA", "CZ1?"]) assert.equal(equipmentLabel(n), "航司 + Trip.com");
});

test("western status uses dated arrival evidence and hides missing or invalid counts", () => {
  const {westernBrief} = context.window.AeroLibrary;
  const CZ = {directions:39, checked:17, failed:0, arrivals:17, identified:4};
  const TV = {directions:44, checked:16, failed:1, arrivals:21, identified:2};
  const summary = {day:"2026-12-31", CZ, TV};
  const line = westernBrief(summary);
  assert.match(line, /12-31 西部跟踪 .*南航 17\/39、藏航 16\/44 .*1 个方向待重试/);
  assert.match(line, /到达 38 个航段，机型已核实 6 个，待核 32 个/);
  for (const bad of [null, {}, {...summary, day:"<script>"}, {...summary, CZ:{...CZ, identified:18}},
                      {...summary, TV:{...TV, checked:45}}, {...summary, TV:{...TV, checked:"16"}}]) {
    assert.equal(westernBrief(bad), "");
  }
  const sc = {directions:18, checked:10, failed:1, arrivals:12, identified:11};
  assert.equal(westernBrief({...summary, "3U":sc}), line +
    "川航另查 10/18 个方向，1 个方向待重试，确认到达 12 个航段，机型已核实 11 个。");
  assert.equal(westernBrief({...summary, "3U":{...sc,identified:13}}), line);
  const empty = {...CZ, arrivals:0, identified:0};
  assert.match(westernBrief({...summary, CZ:empty, TV:empty}), /暂未收到实际到达记录/);
});

test("shared ICAO labels expand only for the exact registration, date and type", () => {
  const api = context.window.AeroLibrary;
  api.setModels({
    CRJ7: {short:"CRJ-550 / 700", variants_since:"2026-12-20", variants:{"CRJ-550":["N563GJ"]}},
    C208: {short:"Caravan", variants_since:"2026-12-20", variants:{"Cessna 208B":["N241BA"]}}
  });
  try {
    assert.equal(api.model("CRJ7", "n563gj", "2026-12-20"), "CRJ-550");
    assert.equal(api.model("CRJ7", "N563GJ", "2026-12-19"), "CRJ-550 / 700");
    assert.equal(api.model("CRJ7", "N563GJX", "2026-12-20"), "CRJ-550 / 700");
    assert.equal(api.model("CRJ7", "N241BA", "2026-12-20"), "CRJ-550 / 700");
    assert.equal(api.model("C208", "N241BA", "2026-12-22"), "Cessna 208B");
    assert.equal(api.model("C208", "N241BA"), "Caravan");
    assert.deepEqual(["CRJ7","C208"].map(api.model), ["CRJ-550 / 700", "Caravan"]);
    assert.equal(api.model("UNKNOWN", "N563GJ", "2026-12-20"), "机型待核实");
  } finally {
    api.setModels({});
  }
});

test("regional jet and turboprop photos require the full registration and trusted hosts", () => {
  const {matchedPhoto,registration} = context.window.AeroLibrary;
  assert.equal(registration(" b32qf "), "B-32QF");
  assert.equal(registration("b3181"), "B-3181");
  for (const [reg, name] of [["B-3181","e190"],["B-3267","e195"],["B-3252","crj-900"],
                             ["PK-TJD","c909"],["VT-IRQ","atr-72"],["S2-AKE","dash-8"]]) {
    const correct = {link:"https://www.planespotters.net/photo/52/" + reg.toLowerCase() + "-" + name,
      thumbnail:{src:"https://t.plnspttrs.net/example.jpg"}};
    const bad = [{}, {link:"invalid"}, {...correct,link:correct.link.replace("/52/","/52/x")},
      {...correct,link:correct.link.replace("-" + name,"a-" + name)},
      {...correct,link:correct.link.replace(".net/",".net.invalid/")},
      {...correct,thumbnail:{src:"https://example.invalid/test.jpg"}}];
    assert.equal(matchedPhoto(bad,reg),null);
    assert.equal(matchedPhoto([...bad,correct],reg).photo,correct);
  }
});
test("retry other sizes and images only for the exact registered aircraft", () => {
  const {matchedPhoto} = context.window.AeroLibrary;
  const one = {link:"https://www.planespotters.net/photo/1/xa-mxc-embraer",
    thumbnail_large:{src:"https://t.plnspttrs.net/a.jpg"}, thumbnail:{src:"https://t.plnspttrs.net/b.jpg"}};
  const two = {...one, thumbnail:{src:"https://t.plnspttrs.net/c.jpg"}};
  const other = {...one, link:one.link.replace("xa-mxc","xa-mxca"), thumbnail:{src:"https://t.plnspttrs.net/d.jpg"}};
  const items = [one, other, two], tried = new Set();
  for (const name of ["a", "b", "c"]) {
    const {src} = matchedPhoto(items, "XA-MXC", tried);
    assert.equal(src, "https://t.plnspttrs.net/" + name + ".jpg");
    tried.add(src);
  }
  assert.equal(matchedPhoto(items, "XA-MXC", tried), null);
  assert.equal(matchedPhoto([{...one, thumbnail_large:{src:"javascript:void(0)"}}], "XA-MXC").src,
    one.thumbnail.src);
});

test("Commons fallback checks the title, thumbnail, author and matching license", () => {
  const {commonsPhoto} = context.window.AeroLibrary;
  const meta = {Artist:{value:'<a rel="nofollow">Liam Thompson</a>'}, License:{value:"cc-by-sa-4.0"},
    LicenseUrl:{value:"https://creativecommons.org/licenses/by-sa/4.0"}, Restrictions:{value:""}};
  const info = {descriptionurl:"https://commons.wikimedia.org/wiki/File:N958JX_(55207615397).jpg",
    thumburl:"https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6d/N958JX_%2855207615397%29.jpg/500px-N958JX_%2855207615397%29.jpg",
    thumbwidth:500, extmetadata:meta};
  const page = {title:"File:N958JX (55207615397).jpg",ns:6,imageinfo:[info]};
  const photo = commonsPhoto([null, page],"N958JX");
  assert.equal(photo.author,"Liam Thompson");
  assert.equal(photo.label,"CC BY-SA 4.0");
  assert.equal(photo.license,meta.LicenseUrl.value);
  assert.equal(photo.link,info.descriptionurl);
  assert.equal(photo.src,info.thumburl);
  assert.equal(commonsPhoto([page], "N958J"),null);
  for (const patch of [{thumbwidth:2400},{thumburl:"https://example.org/test.jpg"},
      {thumburl:info.thumburl.replace("N958JX","N958JXA")}, {descriptionurl:info.descriptionurl.replace("N958","N911")},
      {extmetadata:{...meta, Artist:undefined}}, {extmetadata:{...meta, Restrictions:{value:"restricted"}}},
      {extmetadata:{...meta, License:{value:"cc-by-3.0"}}}, {extmetadata:{...meta, LicenseUrl:{value:"https://wrong.org/"}}}]) {
    assert.equal(commonsPhoto([{...page, imageinfo:[{...info, ...patch}]}],"N958JX"),null);
  }
});
const row = {flight_date: "2026-12-24", origin: "HAK", destination: "TSN", registration: "B-8331"};
const midnight = Date.parse("2026-12-23T16:00:00Z");
const select = (rows, now = midnight) => todayRecord(rows, "HAK", "TSN", now).row;

test("Beijing day boundaries, segments, ambiguous or absent registration", () => {
  assert.equal(select([row], midnight - 1), null);
  assert.equal(select([row], midnight + 86400000), null);
  const other = {...row, destination: "TFU", registration: "B-1234"};
  assert.equal(select([other, row]), row);
  assert.equal(select([other]), null);
  assert.equal(select([row, {...row, registration: "B-1234"}]), null);
  assert.equal(select([{...row, source: "demo"}]), null);
  for (const registration of ["", "UNKNOWN", null]) assert.equal(select([{...row, registration}]), null);
});

test("photo proxy forwards only a validated registration without credentials", async t => {
  const lookup = t.mock.method(globalThis, "fetch", async (url, opts) => {
    assert.equal(url, "https://api.planespotters.net/pub/photos/reg/B-8331");
    assert.deepEqual(Object.keys(opts.headers), ["User-Agent"]);
    return Response.json({photos: []});
  });
  const url = "https://example.org/api/aircraft/";
  const response = await worker.fetch(new Request(url + "B-8331/photo", {headers: {Authorization: "example"}}), {});
  assert.equal(response.status, 200);
  await worker.fetch(new Request(url + "invalid%2Fpath/photo"), {});
  assert.equal(lookup.mock.callCount(), 1);
});

test("default leg favors complete, recent, frequent routes and keeps both airports on switch", () => {
  const view = {window: {}, HTMLElement: class {}, customElements: {define() {}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {choose} = view.window.AeroView;
  const second = {...row, destination:"TFU"};
  const rows = [{...row, destination:"", flight_date:"2026-12-25"}, second, row,
    {...row, flight_date:"2026-12-23"}, {...row, origin:"INC", flight_date:"2026-12-22"}];
  assert.equal(choose(rows).legs.length, 4);
  assert.equal(choose(rows).rows[0], row);
  assert.equal(choose(rows, second).rows.length, 1);
  assert.equal(choose(rows, second).rows[0], second);
  assert.equal(choose(rows, {origin:"INC", destination:"TFU"}).rows.length, 0);
});

test("same date early CZ connection never lends its clocks to an evening aircraft", () => {
  const view = {window: {}, HTMLElement: class {}, customElements: {define() {}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {dayAt, landingClocks} = view.window.AeroView;
  const day = dayAt(-1);
  const early = [day, "URC", "AKU", "00:39", "01:44"];
  const late = [day, "URC", "AKU", "23:42", "00:51(+1)"];
  const other = [day, "URC", "HTN", "00:20", "01:10"];
  const trip = {origin:"URC", destination:"AKU", days:7, landingTimes:[late]};
  const aircraft = new Map([[day, {registration:"B-228N"}]]);
  let {timed, extra} = landingClocks(trip,[other, early],aircraft);
  assert.equal(timed.get(day),late);
  assert.equal(extra.get(day),early);
  trip.landingTimes = [];
  assert.equal(landingClocks(trip,[early],aircraft).timed.size,0);
  assert.equal(landingClocks(trip,[early],new Map()).timed.get(day),early);
  assert.equal(landingClocks(trip,[early, late],new Map()).timed.get(day),late);
  assert.equal(landingClocks(trip,[other],new Map()).extra.size,0);
});

test("background refresh retains only the chosen flight leg, date and calendar page", () => {
  const view = {window: {}, HTMLElement: class {}, customElements: {define() {}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {calendarState} = view.window.AeroView;
  const root = {}, flight = {fn:"TV9827",origin:"LXA",destination:"XIY",days:30};
  const today = "2026-12-30";
  const mount = (change = {}, date = today) => calendarState(root, {...flight,...change}, date);
  const choose = () => Object.assign(mount(),{selected:"2026-12-22",offset:7});
  choose();
  const refreshed = mount({rows:[{registration:"B-32Q0"}]});
  assert.equal(refreshed.selected,"2026-12-22");
  assert.equal(refreshed.offset,7);
  assert.equal(refreshed.rows,undefined);
  assert.equal(calendarState({},flight,today).selected,today);
  assert.equal(mount({days:7}).selected,today);
  for (const change of [{resetCalendar:true},{fn:"TV9828"},{origin:"XNN"},{destination:"CGQ"}]) {
    choose();
    assert.equal(mount(change).selected,today);
  }
  const browsing = mount();
  browsing.offset = 14;
  assert.equal(mount().offset,14);
  assert.equal(mount({},"2026-12-31").selected,"2026-12-31");
  Object.assign(mount(),{selected:"2026-12-24",offset:0});
  assert.equal(mount({},"2026-12-31").offset,7);
  assert.equal(mount({},"2026-12-31").selected,"2026-12-24");
});

test("CZ comparison appears only on the corresponding untyped arrival and route, with no assignment", () => {
  const node = () => ({
    children: [], append(...args) { this.children.push(...args); },
    replaceChildren(...args) { this.children = args; }, prepend(...args) { this.children.unshift(...args); },
    setAttribute(k, v) { this[k] = v; }
  });
  const view = {window:{}, HTMLElement:class {}, customElements:{define(){}}, document:{createElement:node},
    AeroLibrary:{model:m => m === "B38M" ? "737 MAX 8" : m, addFlightLogo() {}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {arrivalsOnly, routeArrivals, dayAt} = view.window.AeroView;
  const day = dayAt(0), fn = "CZ6823", line = [day, "URC", "KHG", "12:00", "14:30"];
  const key = [fn,day,"URC","KHG"].join("/");
  const details = {[key]:["736","B38M",25,9]};
  const root = node();
  const notes = e => e.className === "av-cz-context" ? [e.textContent] : e.children.flatMap(notes);
  arrivalsOnly(root, fn, [line,[day,"KHG","URC","15:00","16:40"]], "", "", details);
  assert.equal(notes(root).length, 1);
  assert.match(notes(root)[0], /本班机型待核.*736.*25.*9.*737 MAX 8/);
  assert.equal(line.length, 5);
  for (const d of [null, {}, {[key]:["736","B38M",2,1]}, {[key]:["736","B38M",25,9,"B-1001"]}]) {
    arrivalsOnly(root, fn, [line], "", "", d);
    assert.deepEqual(notes(root), []);
  }
  routeArrivals(root, [{fn,day,origin:"URC",destination:"KHG",off:"12:00",on:"14:30"}], true,
    () => {}, {}, details);
  assert.equal(notes(root).length, 1);
  assert.match(notes(root)[0], /本班机型待核/);
});

test("the temporary takeoff display rejects stale, future and different-leg reports", () => {
  const view = {window:{}, HTMLElement:class {}, customElements:{define(){}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {departures} = view.window.AeroView;
  const leg = {origin:"CTU",destination:"LXA"};
  const sample = ["2027-01-01","CTU","LXA","07:20","09:24"];
  const now = Date.parse("2027-01-01T09:38:00+08:00");
  const inputs = [sample, ["2026-12-31", ...sample.slice(1)], ["2027-01-01","LXA","CTU","07:20","09:24"],
    [...sample.slice(0,3),"08:00","07:00"], [...sample.slice(0,4),"09:39"], [sample[0],"CTU","LXA","03:20","04:10"],
    [...sample.slice(0,4),"9a:09"], null, [], "CZ6805"];
  assert.equal(departures(inputs, leg, now).length, 1);
  assert.equal(departures([sample], leg, now)[0], sample);
  assert.equal(departures([sample], leg, now + 86400000).length, 0);
});

test("a takeoff survives midnight only for the remaining part of its six hours in Beijing", () => {
  const view = {window:{}, HTMLElement:class {}, customElements:{define(){}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {departures, cancellations} = view.window.AeroView;
  const now = Date.parse("2026-12-31T16:25:00Z");
  const pair = {origin:"AKU", destination:"URC"};
  const late = ["2026-12-31","AKU","URC","22:10","23:20"];
  const today = ["2027-01-01","AKU","URC","00:01","00:08"];
  const invalid = [["2026-12-30", ...late.slice(1)], ["2027-01-02", ...late.slice(1)],
    [...late.slice(0,4),"00:01"], [...late.slice(0,3),"18:25","23:20"], [late[0],"URC","AKU",...late.slice(3)]];
  assert.equal(departures(invalid, pair, now).length, 0);
  assert.equal(departures([late,today], pair, now).length, 2);
  assert.equal(cancellations([late], pair, now).length, 0);
  assert.equal(departures([late], pair, Date.parse("2027-01-01T04:09:59+08:00"))[0], late);
  assert.equal(departures([late], pair, Date.parse("2027-01-01T04:10:00+08:00")).length, 0);
});

test("a cancellation needs a fresh notice for today's exact leg, even before scheduled departure", () => {
  const view = {window:{}, HTMLElement:class {}, customElements:{define(){}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {cancellations, departures} = view.window.AeroView;
  const leg = {origin:"URC", destination:"KHG"};
  const day = "2026-12-31", now = Date.parse(day+"T20:45:00+08:00");
  const sample = [day,"URC","KHG","08:00","20:41"];
  const later = [day,"URC","KHG","22:00","20:41"];
  const invalid = [null, [day,"URC","KHG","08:00","14:45"], [day,"KHG","URC","08:00","20:41"],
    [day,"URC","KHG","25:01","20:41"], [day,"URC","KHG","08:00","20:46"], [...sample,"extra"]];
  assert.equal(cancellations(invalid, leg, now).length, 0);
  assert.equal(cancellations([sample,later], leg, now).length, 2);
  assert.equal(departures([sample,later], leg, now).length, 0);
  assert.equal(cancellations([sample], leg, now + 4*3600000).length, 0);
  assert.equal(cancellations(undefined, leg, now).length, 0);
});

test("untyped arrivals stay on the selected leg and out of reverse routes", () => {
  const view = {window: {}, HTMLElement:class {}, customElements:{define(){}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {movements, routeMovements, dayAt} = view.window.AeroView;
  const items = {
    TV9917:[[dayAt(-1),"LXA","MIG","10:17","12:07"],[dayAt(-1),"MIG","HGH","12:48","15:00"]],
    TV9918:[[dayAt(0),"MIG","LXA","10:37","13:11"]],
    TV9999:[[dayAt(-7),"LXA","MIG","08:01","09:11"],null]
  };
  const forward = routeMovements(items,7,(a,b)=>a==="LXA" && b==="MIG");
  assert.equal(forward.length,1);
  assert.equal(forward[0].fn,"TV9917");
  assert.equal(forward[0].on,"12:07");
  const both = routeMovements(items,7,(a,b)=>[a,b].includes("LXA"));
  assert.equal(both.length,2);
  assert.equal(both[0].fn,"TV9918");
  const selected = movements(items.TV9917,7,{origin:"MIG",destination:"HGH"});
  assert.equal(selected.length,1);
  assert.equal(selected[0][4],"15:00");
  assert.equal(routeMovements(undefined,7,()=>true).length,0);
});

test("confirmed arrivals use the Beijing date window, separate from typed legs", () => {
  const view = {window: {}, HTMLElement: class {}, customElements: {define() {}}};
  vm.runInNewContext(readFileSync(new URL("../frontend/js/flight-view.js", import.meta.url), "utf8"), view);
  const {movements, dayAt} = view.window.AeroView;
  const rows = [-7, -6, -1, 1].map(i => [dayAt(i),"URC","KHG","23:10","00:15(+1)"]);
  const arrivals = movements([...rows, [], null], 7);
  assert.equal(arrivals.length, 2);
  assert.equal(arrivals[0], rows[2]);
  assert.equal(arrivals[1], rows[1]);
  assert.equal(movements(null,7).length, 0);
});
