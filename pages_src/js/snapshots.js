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
    const run = Date.parse(data.cloud_status?.last_run_bjt);
    if (current && (time < Date.parse(current.generated_at_bjt)
        || (Number.isFinite(Date.parse(current.cloud_status?.last_run_bjt))
          && !(run >= Date.parse(current.cloud_status.last_run_bjt))))) return false;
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
  async function digest(part) {
    const raw = new TextEncoder().encode(JSON.stringify(part));
    const bytes = await window.crypto.subtle.digest("SHA-256", raw);
    return Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, "0")).join("");
  }
  async function daily(current, info) {
    const version = Date.parse(info.generated_at_bjt);
    const {days, ...data} = await request("./data/index.json?t=" + version, 30000);
    if (!Array.isArray(days) || !days.length || data.generated_at_bjt !== info.generated_at_bjt
        || data.cloud_status?.last_run_bjt !== info.last_run_bjt
        || data.stats?.total_records !== info.records) throw new Error("索引正在更新");
    // Existing version-one caches work too. Index locally, never edit a saved record.
    const old = new Map();
    current.records.forEach((row, i) => {
      if (!old.has(row[1])) old.set(row[1], {records:[], leg_sources:{}});
      const part = old.get(row[1]);
      if (current.leg_sources?.[i]) part.leg_sources[part.records.length] = current.leg_sources[i];
      part.records.push(row);
    });
    data.records = [];
    data.leg_sources = {};
    let previous = "";
    for (const {day, count, sha256} of days) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || day <= previous || !/^[a-f0-9]{64}$/.test(sha256)
          || !Number.isSafeInteger(count) || count < 1) throw new Error("日期索引无效");
      previous = day;
      let part = old.get(day);
      if (part?.records.length !== count || await digest(part) !== sha256) {
        part = await request("./data/days/" + day + ".json?v=" + sha256, 45000);
        if (part?.records?.length !== count || !part.records.every(row => row[1] === day)
            || await digest(part) !== sha256) throw new Error("单日快照校验失败");
      }
      for (const [i, source] of Object.entries(part.leg_sources)) {
        if (!/^\d+$/.test(i) || +i >= count) throw new Error("航段来源索引无效");
        data.leg_sources[data.records.length + Number(i)] = source;
      }
      for (const row of part.records) data.records.push(row);
    }
    if (!valid(data, current)) throw new Error("增量快照不完整");
    return data;
  }
  async function latest(current, checkOnly, onUpdate = () => {}) {
    let info;
    if (current) {
      try {
        info = await request("./data/health.json?t=" + Date.now(), 15000);
      } catch (error) {
        if (checkOnly) throw error; // a manual refresh can still try the full bundle
      }
    }
    const published = Date.parse(info?.generated_at_bjt);
    if (info) {
      if (!Number.isFinite(published)) throw new Error("无效发布时间");
      if (published < Date.parse(current.generated_at_bjt)) throw new Error("索引更新滞后");
      if (published === Date.parse(current.generated_at_bjt)) return null;
      if (info.daily_version === 1 && window.crypto?.subtle) {
        onUpdate("同步中");
        try { return await daily(current, info); }
        catch { /* A deployment can change while reading. Verify a whole snapshot instead. */ }
      }
    }
    onUpdate(current ? "完整同步中" : "首次加载中");
    const data = await request(resource.href + "?t=" + Date.now(), 120000);
    if (!valid(data, current) || Date.parse(data.generated_at_bjt) < published
        || (data.generated_at_bjt === info?.generated_at_bjt && Number.isSafeInteger(info.records)
            && data.records.length !== info.records)) throw new Error("快照无效或版本较旧");
    return data;
  }
  return {latest, restore, persist, valid};
})();
