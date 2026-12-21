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
    get(keys) { if (!Array.isArray(keys)) return null; return new Map(keys.map(k => [k, store.get(k)])); },
  }};
  const now = Date.now();
  t.mock.method(globalThis, "fetch", async () => Response.json({now, ac: [aircraft]}));
  await worker.scheduled({scheduledTime: now}, env);
  const url = "https://example.org/" + Math.floor(now / 3600000);
  const result = await worker.fetch(new Request(url), env);
  assert.deepEqual((await result.json()).samples, [{at: now, source: "adsb_lol", rows: observations({ac: [aircraft]})}]);
  assert.equal((await worker.fetch(new Request(url, {method: "POST"}), env)).status, 404);
  assert.equal((await worker.fetch(new Request("https://example.org/100000"), env)).status, 404);
});

test("429 pauses the primary and retains successful regional reads", async (t) => {
  const store = new Map();
  const now = Date.now();
  const env = {RADAR: {
    get: key => store.get(key),
    put(key, value, options) {
      if (key === "lol-pause") assert.equal(options.expirationTtl, 7200);
      store.set(key, value);
    },
  }};
  t.mock.method(globalThis, "setTimeout", fn => fn());
  let primary = 0;
  let regional = 0;
  t.mock.method(globalThis, "fetch", async url => {
    if (url.startsWith("https://api.adsb.lol/")) {
      primary++;
      return new Response(null, {status: 429, headers: {"Retry-After": "7200"}});
    }
    assert.ok(url.startsWith("https://opendata.adsb.fi/api/v3/"));
    if (++regional % 2 === 0) return new Response(null, {status: 503});
    return Response.json({now, ac: [aircraft]});
  });
  for (const scheduledTime of [now, now + 240000]) {
    await worker.scheduled({scheduledTime}, env);
    const batch = JSON.parse(store.get(String(Math.floor(scheduledTime / 240000))));
    assert.equal(batch.source, "adsb_fi");
    assert.equal(batch.rows.length, scheduledTime === now ? 3 : 2);
  }
  assert.equal(primary, 1);
  assert.equal(regional, 10);
});
