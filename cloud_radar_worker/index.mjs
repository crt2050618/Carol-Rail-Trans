// One scheduled request per four minutes. No on-demand upstream requests.
const batches = [
  "A320,A20N,A319,A19N",
  "B738,B739,B737,C919,AJ27",
  "A321,A21N,B38M,E190,E195,CRJ9,AT76,MA60",
  "A359,A35K,A333,A332,A339,B789,B788,B78X,B77W,B772,B748,B744,A388,B77L,B763,B752,B74Y,A306,A310,B734,B733",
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

export default {
  async scheduled(event, env) {
    const slot = Math.floor(event.scheduledTime / slotMs);
    const types = batches[slot % batches.length];
    const response = await fetch("https://api.adsb.lol/v2/type/" + types, {
      headers: {"User-Agent": "AeroPattern/1.0 (non-commercial flight history)"},
    });
    if (!response.ok) throw new Error("ADS-B HTTP " + response.status);
    const data = await response.json();
    if (!Array.isArray(data.ac) || !(Math.abs(data.now - Date.now()) < 180000))
      throw new Error("Invalid or stale ADS-B snapshot");
    const record = {at: data.now, rows: observations(data)};
    await env.RADAR.put(String(slot), JSON.stringify(record), {expirationTtl: 26 * 3600});
  },

  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    const hour = Number(path.slice(1));
    const current = Math.floor(Date.now() / hourMs);
    if (request.method !== "GET" || !/^\/[0-9]{6}$/.test(path) || hour > current || hour < current - 24)
      return new Response("Use GET /<UTC epoch hour> for the last 24 hours", {status: 404});
    const keys = Array.from({length: 15}, (_, i) => String(hour * 15 + i));
    const values = await env.RADAR.get(keys, "text");
    const parts = [...values.values()].filter(Boolean);
    return new Response('{"source":"https://www.adsb.lol/","license":"ODbL-1.0","samples":[' +
      parts.join(",") + "]}", {headers: {"Content-Type": "application/json", "Cache-Control": "public,max-age=60"}});
  },
};
