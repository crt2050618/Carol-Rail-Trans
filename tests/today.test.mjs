import assert from "node:assert/strict";
import test from "node:test";
import vm from "node:vm";
import {readFileSync} from "node:fs";
import worker from "../cloud_auth_worker/src/index.js";

const context = {window: {}, URL, document: {currentScript: {src: "https://example.org/js/library.js"}}};
vm.runInNewContext(readFileSync(new URL("../frontend/js/library.js", import.meta.url), "utf8"), context);
const {todayRecord} = context.window.AeroLibrary;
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
