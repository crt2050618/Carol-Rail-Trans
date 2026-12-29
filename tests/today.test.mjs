import assert from "node:assert/strict";
import test from "node:test";
import vm from "node:vm";
import {readFileSync} from "node:fs";
import worker from "../cloud_auth_worker/src/index.js";

const context = {window: {}, URL, document: {currentScript: {src: "https://example.org/js/library.js"}}};
vm.runInNewContext(readFileSync(new URL("../frontend/js/library.js", import.meta.url), "utf8"), context);
const {todayRecord} = context.window.AeroLibrary;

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
