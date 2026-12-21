import test from "node:test";
import assert from "node:assert/strict";
import worker from "../cloud_radar_worker/index.mjs";
import {checkRadar} from "../cloud_radar_worker/watchdog.mjs";

for (const [age, enabled, active, status, expected] of [
  [60, false, false, 204, "authorization_required"],
  [5, true, false, 204, "fresh"],
  [10, true, true, 204, "in_progress"],
  [10, true, false, 204, "dispatched"],
  [null, true, false, 403, "github_403"],
]) {
  test("watchdog " + expected, async t => {
    const now = Date.now();
    const at = n => new Date(now - n * 60000).toISOString();
    const store = new Map();
    const env = {GITHUB_DISPATCH_TOKEN: enabled ? "mock-only" : "",
      RADAR: {put: (k,v) => store.set(k, JSON.parse(v)), get: k => store.get(k)}};
    let calls = 0;
    t.mock.method(globalThis, "fetch", async (url, opts) => {
      if (url.includes("health.json")) {
        assert.equal(opts.headers, undefined);
        if (age === null) throw Error("offline");
        return Response.json({last_run_bjt: at(age)});
      }
      assert.equal(new URL(url).host, "api.github.com");
      if (url.includes("/runs?")) {
        return Response.json({workflow_runs: active ? [{status:"queued",created_at:at(1)}] : []});
      }
      calls++;
      assert.equal(opts.method, "POST");
      assert.deepEqual(JSON.parse(opts.body), {ref:"main"});
      return new Response(null, {status});
    });
    await checkRadar(env, now);
    const result = await (await worker.fetch(new Request("https://example.org/health"), env)).json();
    assert.equal(result.last.state, expected);
    assert.equal(JSON.stringify(result).includes("mock-only"), false);
    assert.equal(calls, Number(expected === "dispatched" || expected === "github_403"));
  });
}

test("a transient failure retries through the independent radar cron", async t => {
  const now = Date.now();
  const store = new Map([["watchdog", {checked: new Date(now - 180000).toISOString(), state: "github_unreachable"}],
    ["lol-pause", "1"], ["fi-pause", "1"]]);
  const env = {GITHUB_DISPATCH_TOKEN: "mock-only",
    RADAR: {put: (k,v) => store.set(k, JSON.parse(v)), get: k => store.get(k)}};
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (url, opts) => {
    if (url.includes("health.json")) return new Response(null, {status: 503});
    assert.equal(opts.redirect, "manual");
    if (url.includes("/runs?")) return Response.json({workflow_runs: []});
    posts++;
    return new Response(null, {status: 204});
  });
  for (let i = 0; i < 2; i++) {
    const pending = [];
    await worker.scheduled({scheduledTime: now, cron: "*/4 * * * *"}, env, {waitUntil: p => pending.push(p)});
    await Promise.all(pending);
  }
  assert.equal(store.get("watchdog").state, "dispatched");
  assert.equal(posts, 1);
});
