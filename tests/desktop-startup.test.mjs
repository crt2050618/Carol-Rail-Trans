import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {setImmediate as tick} from "node:timers/promises";
import test from "node:test";
import vm from "node:vm";

function desktop() {
  const nodes = new Map(), requests = [], results = [], errors = [];
  function element(id) {
    if (!nodes.has(id)) nodes.set(id, {
      value: "", classList: {add() {}, remove() {}},
      addEventListener(event, handler) { this[event] = handler; },
      querySelectorAll: () => [], querySelector: () => null
    });
    return nodes.get(id);
  }
  const document = Object.assign(element("document"), {
    currentScript: {src: "http://localhost/static/js/library.js"},
    getElementById: element, createElement: () => element(Symbol())
  });
  let resolve, reject;
  const settings = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  const context = {document, URL, URLSearchParams, location: {search: ""}, setInterval() {}};
  context.window = context;
  function load(file) {
    const path = new URL("../frontend/js/" + file + ".js", import.meta.url);
    vm.runInNewContext(readFileSync(path, "utf8"), context);
  }
  load("library");
  Object.assign(context.AeroLibrary, {init() {}, remember() {}, mountPhoto() {}, addFlightLogos() {}});
  context.AeroUI = {initTheme() {}, esc: String, sourceBadge: () => "", showToast: msg => errors.push(msg)};
  context.AeroAPI = {
    getSettings() { requests.push("settings"); return settings; },
    getAuthStatus: () => new Promise(() => {}), // Keep unrelated startup panels idle.
    async getFlightPattern(fn) { requests.push(fn); return {flight_no: fn, found: false}; },
    async compareRoute() { requests.push("route"); return {flight_count: 0}; },
    async getAircraftHistory(registration) {
      requests.push(registration);
      return {registration, top_routes: [], top_flights: [],
        records: [{flight_no: "CZ6691", actual_aircraft: "B38M", flight_date: "2026-12-30"}]};
    }
  };
  context.AeroView = {
    movements: () => [{}], departures: () => [], cancellations: () => [],
    arrivalsOnly: (_, fn) => results.push([fn, context.AeroLibrary.model("B38M")]),
    routeMovements() { results.push(["route", context.AeroLibrary.model("B38M")]); return []; }
  };
  load("app");
  document.DOMContentLoaded();
  function search(fn) {
    element("flightInput").value = fn;
    element("btnSearchFlight").click();
  }
  return {element, search, resolve, reject, requests, results, errors};
}

test("first desktop queries start in parallel but render with the same aircraft reference", async () => {
  const {element, search, resolve, requests, results, errors} = desktop();
  search("CZ6945");
  search("CZ6691");
  element("routeOrigin").value = "KHG";
  element("routeDest").value = "URC";
  element("btnCompareRoute").click();
  element("regInput").value = "B-205L";
  element("btnSearchReg").click();
  await tick();
  assert.deepEqual(requests, ["settings", "CZ6945", "CZ6691", "route", "B-205L"]);
  assert.deepEqual(results, []);
  resolve({aircraft_ref: {B38M: {short: "737 MAX 8"}}, settings: {ai: {providers: {}}}});
  await tick();
  assert.deepEqual(errors, []);
  assert.deepEqual(results, [["CZ6691", "737 MAX 8"], ["route", "737 MAX 8"]]);
  assert.match(element("regResultContainer").innerHTML, /737 MAX 8/);
});

test("failed desktop metadata still permits queries with the original ICAO code", async () => {
  const {search, reject, results, errors} = desktop();
  search("CZ6691");
  reject(new Error("unavailable"));
  await tick();
  assert.deepEqual(results, [["CZ6691", "B38M"]]);
  assert.equal(errors.length, 1);
  assert.match(errors[0], /unavailable/);
});
