import assert from "node:assert/strict";
import test from "node:test";
import worker, { observations } from "../cloud_radar_worker/index.mjs";

const aircraft = {flight: "CCA1501 ", hex: "780abc", r: "B-1000", t: "A333",
                  alt_baro: 30000, gs: 410, seen: 2, lat: 37, lon: 116};

test("only fresh airborne records, no positions or telemetry in cache", () => {
  const ac = [aircraft, {...aircraft, seen: 150}, {...aircraft, alt_baro: "ground"},
              {...aircraft, flight: ""}, {...aircraft, gs: 10},
              {...aircraft, hex: "abcd12", r: "N1000", lat: 42, lon: -90}];
  assert.deepEqual(observations({ac}), [["CCA1501", "A333", "B-1000", "780abc"]]);
});

test("scheduled write, hourly read and restricted access", async (t) => {
  const store = new Map();
  const env = {RADAR: {
    put(k, value, {expirationTtl}) {
      assert.equal(expirationTtl, 93600);
      store.set(k, value);
    },
    get(keys) { return new Map(keys.map(k => [k, store.get(k)])); },
  }};
  const now = Date.now();
  t.mock.method(globalThis, "fetch", async () => Response.json({now, ac: [aircraft]}));
  await worker.scheduled({scheduledTime: now}, env);
  const url = "https://example.org/" + Math.floor(now / 3600000);
  const result = await worker.fetch(new Request(url), env);
  assert.deepEqual((await result.json()).samples, [{at: now, rows: observations({ac: [aircraft]})}]);
  assert.equal((await worker.fetch(new Request(url, {method: "POST"}), env)).status, 404);
  assert.equal((await worker.fetch(new Request("https://example.org/100000"), env)).status, 404);
});
