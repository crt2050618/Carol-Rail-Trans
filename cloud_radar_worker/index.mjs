import {checkRadar, WATCH_CRON} from "./watchdog.mjs";
// Scheduled requests only. Never expose an upstream proxy.
const batches = [
  "A320,A20N,A319,A19N",
  "B738,B739,B737,C919,AJ27",
  "A321,A21N,B38M,E190,E195,CRJ9,AT76,MA60",
  "A359,A35K,A333,A332,A339,B789,B788,B78X,B77W,B772,B748,B744,A388,B77L,B763,B752,B74Y,A306,A310,B734,B733",
];
const zones = [
  [[40,116.5],[31.2,121.5],[22.8,113.8],[30.6,104],[34.4,108.9]],
  [[30.7,114.2],[41.8,123.4],[25.1,102.9],[36.5,120.4],[26.1,119.3]],
  [[29.7,106.6],[20,110.3],[43.9,87.5],[45.8,126.5],[36.6,103.8]],
  [[26.6,106.7],[40.8,111.8],[43.8,125.3],[29.3,91],[25.08,121.23]],
];
const slotMs = 240000;
const hourMs = 3600000;

export function observations(data) {
  const rows = [];
  for (const a of data.ac || []) {
    if (!(a.alt_baro > 0) || !(a.gs > 60) || !(a.seen >= 0 && a.seen < 90)) continue;
    const flight = (a.flight || "").trim();
    if (!/^[A-Z0-9]{2,3}[0-9]{1,4}[A-Z]{0,2}$/.test(flight)) continue;
    // Keep Chinese fleets abroad and other airlines near China. No location in storage.
    if (!(/^B-/.test(a.r) || /^(78|79|7a|7b|899)/i.test(a.hex) ||
          (a.lat >= 15 && a.lat <= 55 && a.lon >= 72 && a.lon <= 137))) continue;
    if (!/^[0-9a-f]{6}$/i.test(a.hex) || !/^[A-Z0-9]{2,4}$/.test(a.t)) continue;
    rows.push([flight, a.t, a.r || "", a.hex]);
  }
  return rows;
}

async function retryWatchdog(env) {
  const last = await env.RADAR.get("watchdog", "json");
  if (!last || !/^(github_unreachable|github_5\d\d)$/.test(last.state)) return;
  const age = Date.now() - Date.parse(last.checked);
  if (age >= 60000 && age < 8 * 60000) await checkRadar(env);
}

export default {
  async scheduled(event, env, ctx) {
    if (event.cron === WATCH_CRON) return checkRadar(env);
    if (env.GITHUB_DISPATCH_TOKEN && ctx) ctx.waitUntil(retryWatchdog(env));
    const slot = Math.floor(event.scheduledTime / slotMs);
    const types = batches[slot % batches.length];
    const opts = {headers: {"User-Agent": "AeroPattern/1.0 (non-commercial flight history)"}};
    let record;
    if (!await env.RADAR.get("lol-pause")) {
      try {
        const response = await fetch("https://api.adsb.lol/v2/type/" + types, opts);
        if (response.status === 429) {
          const raw = response.headers.get("Retry-After");
          const delay = Number(raw) || (Date.parse(raw) - Date.now()) / 1000 || 3600;
          await env.RADAR.put("lol-pause", "1", {expirationTtl: Math.max(600, Math.ceil(delay))});
        }
        if (response.ok) {
          const data = await response.json();
          if (Array.isArray(data.ac) && Math.abs(data.now - Date.now()) < 180000)
            record = {at: data.now, source: "adsb_lol", rows: observations(data)};
        }
      } catch { /* independent regional fallback below */ }
    }
    if (!record) {
      const rows = [];
      let at = 0;
      const outcomes = [];
      if (await env.RADAR.get("fi-pause")) return;
      for (const [lat, lon] of zones[slot % zones.length]) {
        try {
          const response = await fetch(`https://opendata.adsb.fi/api/v3/lat/${lat}/lon/${lon}/dist/250`, opts);
          outcomes.push(response.status);
          if ([401, 403, 429].includes(response.status)) {
            const raw = response.headers.get("Retry-After");
            const delay = Number(raw) || (Date.parse(raw) - Date.now()) / 1000 || 600;
            await env.RADAR.put("fi-pause", "1", {expirationTtl: Math.max(240, Math.ceil(delay))});
            break;
          }
          if (response.ok) {
            const data = await response.json();
            if (Array.isArray(data.ac) && Math.abs(data.now - Date.now()) < 180000) {
              at = data.now;
              rows.push(...observations(data));
            } else outcomes.push("stale:" + (Date.now() - data.now));
          }
        } catch (err) { outcomes.push(err.name); }
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
      if (!at) {
        await env.RADAR.put("last-error", JSON.stringify({at: Date.now(), outcomes}), {expirationTtl: 3600});
        return;
      }
      record = {at, source: "adsb_fi", rows};
    }
    console.log(record.source, record.rows.length);
    await env.RADAR.put(String(slot), JSON.stringify(record), {expirationTtl: 26 * 3600});
  },

  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (request.method === "GET" && path === "/health") {
      const last = await env.RADAR.get("watchdog", "json");
      return Response.json({configured: Boolean(env.GITHUB_DISPATCH_TOKEN), last},
                           {headers: {"Cache-Control": "no-store"}});
    }
    const hour = Number(path.slice(1));
    const current = Math.floor(Date.now() / hourMs);
    if (request.method !== "GET" || !/^\/[0-9]{6}$/.test(path) || hour > current || hour < current - 24)
      return new Response("Use GET /<UTC epoch hour> for the last 24 hours", {status: 404});
    const keys = Array.from({length: 15}, (_, i) => String(hour * 15 + i));
    const values = await env.RADAR.get(keys, "text");
    const parts = [...values.values()].filter(Boolean);
    return new Response('{"adsb_lol":"https://www.adsb.lol/ ODbL-1.0","adsb_fi":"https://adsb.fi/ personal non-commercial","samples":[' +
      parts.join(",") + "]}", {headers: {"Content-Type": "application/json", "Cache-Control": "public,max-age=60"}});
  },
};
