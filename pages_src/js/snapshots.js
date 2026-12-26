// Only the public flight bundle can be persisted here. No credentials or API responses.
window.AeroSnapshots = (() => {
  const cacheName = "aeropattern-public-data-v1";
  const resource = new URL("./data/bundle.json", location.href);
  const auth = "https://aeropattern-auth.cloud-auth-worker.workers.dev";
  function valid(data, current) {
    const time = Date.parse(data?.generated_at_bjt);
    const rows = data?.records;
    if (!Number.isFinite(time) || data.schema_version !== 1 || !Array.isArray(rows)
        || !rows.length || rows.length !== data.stats?.total_records
        || !Array.isArray(data.stats.top_aircraft) || !data.aircraft_ref || !data.airports
        || !data.airlines || !data.fleet || (data.auth_api_base && data.auth_api_base !== auth)) return false;
    if (current && (time < Date.parse(current.generated_at_bjt)
        || Date.parse(data.cloud_status?.last_run_bjt) < Date.parse(current.cloud_status?.last_run_bjt))) return false;
    return rows.every(row => Array.isArray(row) && row.length === 8
      && typeof row[0] === "string" && row[0] && /^\d{4}-\d{2}-\d{2}$/.test(row[1])
      && typeof row[2] === "string" && typeof row[3] === "string" && typeof row[4] === "string"
      && typeof row[5] === "string" && typeof row[6] === "string" && (row[7] === 0 || row[7] === 1));
  }
  async function request(url, ms) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), ms);
    try {
      const response = await fetch(url, {cache:"no-store", signal:controller.signal});
      if (!response.ok) throw new Error("HTTP " + response.status);
      return await response.json();
    } finally { clearTimeout(timer); }
  }
  async function restore() {
    try {
      const cache = await caches.open(cacheName);
      const response = await cache.match(resource);
      if (!response) return null;
      const data = await response.json();
      return valid(data) ? data : null;
    } catch { return null; }
  }
  async function persist(data) {
    try {
      const cache = await caches.open(cacheName);
      const old = await cache.match(resource);
      if (Date.parse(old?.headers.get("X-Aero-Date")) >= Date.parse(data.generated_at_bjt)) return;
      await cache.put(resource, new Response(JSON.stringify(data), {
        headers:{"Content-Type":"application/json","X-Aero-Date":data.generated_at_bjt}
      }));
    } catch { /* Private browsing or low disk space: keep the live session. */ }
  }
  async function latest(current, checkOnly) {
    let version = Date.now();
    if (current && checkOnly) {
      const info = await request("./data/health.json?t=" + version, 12000);
      const published = Date.parse(info.generated_at_bjt);
      if (!Number.isFinite(published)) throw new Error("无效发布时间");
      if (published < Date.parse(current.generated_at_bjt)) throw new Error("索引更新滞后");
      if (published === Date.parse(current.generated_at_bjt)) return null;
      version = published;
    }
    const data = await request(resource.href + "?t=" + version, 45000);
    if ((checkOnly && current && Date.parse(data.generated_at_bjt) < version) || !valid(data, current)) throw new Error("快照无效或版本较旧");
    return data;
  }
  return {latest, restore, persist, valid};
})();
