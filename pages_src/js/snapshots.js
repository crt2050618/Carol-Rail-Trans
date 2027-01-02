// Only public snapshots are cached. User records, credentials and API replies stay separate.
window.AeroSnapshots = (() => {
  const cacheName = "aeropattern-public-data-v1";
  const resource = new URL("./data/bundle.json", location.href);
  const manifest = new URL("./data/index.json", location.href);
  const auth = "https://aeropattern-auth.cloud-auth-worker.workers.dev";
  const Store = window.AeroFlightStore;
  const canPack = Store && window.crypto?.subtle;
  const packed = data => Store && data?.records instanceof Store;
  const version = response => Date.parse(response?.headers.get("X-Aero-Date")) || 0;
  const path = (d, columns = false) => "./data/days/" + d.day + (columns ? ".cols" : "") + ".json?v=" + d.sha256;
  const key = d => new URL(path(d), location.href).href;

  function validHeader(data, current) {
    const time = Date.parse(data?.generated_at_bjt);
    const run = Date.parse(data?.cloud_status?.last_run_bjt);
    return Number.isFinite(time) && data.schema_version === 1 && data.stats?.total_records > 0
      && Array.isArray(data.stats.top_aircraft) && data.aircraft_ref && data.airports
      && data.airlines && data.fleet && (!data.auth_api_base || data.auth_api_base === auth)
      && (!current || (time >= Date.parse(current.generated_at_bjt)
        && (!Number.isFinite(Date.parse(current.cloud_status?.last_run_bjt))
          || run >= Date.parse(current.cloud_status.last_run_bjt))));
  }
  function validRow(row) {
    return Array.isArray(row) && row.length === 8
      && typeof row[0] === "string" && row[0] && /^\d{4}-\d{2}-\d{2}$/.test(row[1])
      && typeof row[2] === "string" && typeof row[3] === "string" && typeof row[4] === "string"
      && typeof row[5] === "string" && typeof row[6] === "string" && (row[7] === 0 || row[7] === 1);
  }
  function valid(data, current) {
    return Boolean(validHeader(data, current) && data.records?.length === data.stats.total_records
      && (packed(data) || (Array.isArray(data.records) && data.records.every(validRow))));
  }
  // Some WebViews and proxies ignore fetch priority. Give the active small
  // lookup a head start before starting another whole-day download. Never
  // interrupt a transfer, and never let a stalled lookup block a full sync.
  let foreground;
  async function waitForLookup(lookup) {
    let timer;
    try {
      await Promise.race([lookup, new Promise(resolve => { timer = setTimeout(resolve, 8000); })]);
    } catch { /* A failed lookup needs the full snapshot as fallback. */ }
    finally { clearTimeout(timer); }
  }

  async function request(url, ms, bytes = false, priority = "auto", signal) {
    if (priority === "low" && foreground) await waitForLookup(foreground);
    const controller = new AbortController();
    const cancel = () => controller.abort();
    if (signal?.aborted) throw new Error("查询已取消");
    signal?.addEventListener("abort", cancel, {once:true});
    const timer = setTimeout(cancel, ms);
    try {
      const response = await fetch(url, {cache:"no-store", priority, signal:controller.signal});
      if (!response.ok) {
        const error = new Error("HTTP " + response.status);
        error.retry = [502,503,504].includes(response.status) && !response.headers.has("Retry-After");
        throw error;
      }
      return bytes ? await response.arrayBuffer() : await response.json();
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", cancel);
    }
  }

  // One bounded retry for a small, public lookup. Never retry a cancelled
  // search, a rate limit, a missing file or data that failed verification.
  async function quick(url, bytes = false, signal) {
    try {
      return await request(url, 15000, bytes, "high", signal);
    } catch (error) {
      if (signal?.aborted || !(error.retry || ["AbortError","TypeError"].includes(error.name))) throw error;
      return request(url, 24000, bytes, "high", signal);
    }
  }
  async function restore() {
    try {
      const cache = await caches.open(cacheName);
      const old = await cache.match(resource);
      const index = canPack && await cache.match(manifest);
      if (index && version(index) >= version(old)) {
        try { return await daily(null, null, await index.json()); }
        catch { /* A cache eviction must not expose a partial archive. */ }
      }
      if (!old) return null;
      const data = await old.json();
      return valid(data) ? data : null;
    } catch { return null; }
  }
  async function persist(data) {
    async function save() {
      if (!valid(data)) return;
      const cache = await caches.open(cacheName);
      const old = await cache.match(resource), index = await cache.match(manifest);
      if (Math.max(version(old),version(index)) >= Date.parse(data.generated_at_bjt)) return;
      const headers = {"Content-Type":"application/json","X-Aero-Date":data.generated_at_bjt};
      if (!packed(data)) {
        await cache.put(resource, new Response(JSON.stringify(data), {headers}));
        return;
      }
      // Point to the new immutable days only after every part was cached.
      const {records, ...meta} = data;
      const next = new Set(meta.days.map(key));
      const stored = new Set((await cache.keys()).map(req => req.url));
      if (meta.days.length !== records.parts.length || [...next].some(url => !stored.has(url))) return;
      await cache.put(manifest, new Response(JSON.stringify(meta), {headers}));
      if (old) await cache.delete(resource);
      // Never clear the cache or remove another tab's in-progress writes.
      if (index) {
        for (const day of (await index.json()).days) {
          if (!next.has(key(day))) await cache.delete(key(day));
        }
      }
    }
    try {
      if (window.navigator?.locks) await window.navigator.locks.request(cacheName, save);
      else await save();
    } catch { /* Private browsing or low disk space: keep the live session. */ }
  }
  async function digest(bytes) {
    const hash = await window.crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
  }
  function expand(columns, day, count) {
    if (!Array.isArray(columns) || columns.length !== 8
        || !columns.every(col => Array.isArray(col) && col.length === count))
      throw new Error("单日列数或记录数不符");
    const [numbers, origins, destinations, models, tails, carriers, wide, sources] = columns;
    const records = new Array(count), leg_sources = {};
    let previous = 0;
    for (let i = 0; i < count; i++) {
      let fn = numbers[i];
      if (Number.isSafeInteger(fn)) {
        previous += fn;
        if (previous < 1 || previous > 9999) throw new Error("航班号无效");
        fn = carriers[i] + previous;
      }
      records[i] = [fn, day, origins[i], destinations[i], models[i], tails[i], carriers[i], wide[i]];
      if (typeof sources[i] !== "string") throw new Error("数据来源无效");
      if (sources[i]) leg_sources[i] = sources[i];
    }
    return new TextEncoder().encode(JSON.stringify({records, leg_sources}));
  }
  async function download(dayInfo, signal) {
    const {day, count, sha256} = dayInfo;
    if (dayInfo.columns === 1) {
      try {
        const raw = expand(await request(path(dayInfo, true), 110000, false, "low", signal), day, count);
        if (await digest(raw) === sha256) return raw;
      } catch { /* Retry this date with the original representation. */ }
    }
    const raw = await request(path(dayInfo), 110000, true, "low", signal);
    if (await digest(raw) !== sha256) throw new Error("单日快照校验失败");
    return raw;
  }
  async function readRatings(bytes, sha256) {
    if (!/^[a-f0-9]{64}$/.test(sha256) || await digest(bytes) !== sha256)
      throw new Error("航段评分校验失败");
    const scores = await new Response(bytes).json();
    if (!scores || typeof scores !== "object" || Array.isArray(scores)) throw new Error("航段评分无效");
    return scores;
  }

  // Only the requested number may be shown before all dates have loaded.
  // Buckets contain every available date, leg and source for their numbers.
  async function byFlight(index, fn, signal) {
    const match = /^[A-Z0-9]{2}[A-Z]?(\d{1,5})[A-Z]?$/.exec(fn);
    if (signal?.aborted || !canPack || !/^[A-Z0-9]{2,12}$/.test(fn) || !index?.flight_groups) return null;
    const bucket = match ? Number(match[1]) % 256 :
      [...fn].reduce((n,c) => (n * 31 + c.charCodeAt(0)) % 256, 0);
    const group = bucket.toString(16).padStart(2, "0");
    const entry = index.flight_groups[group];
    if (!Array.isArray(entry)) return null;
    const [count, hash] = entry;
    if (!Number.isSafeInteger(count) || count < 1 || count > index.stats.total_records
        || !/^[a-f0-9]{64}$/.test(hash)) return null;
    const scoreHash = index.rating_groups?.[group];
    if (index.rating_groups && !/^[a-f0-9]{64}$/.test(scoreHash)) return null;
    const lookup = foreground = Promise.all([
      quick("./data/flights/" + group + ".json.gz?v=" + hash, true, signal),
      scoreHash && quick("./data/ratings/" + group + ".json?v=" + scoreHash, true, signal)
        .then(raw => readRatings(raw, scoreHash))
    ]);
    let bytes, ratings;
    try { [bytes, ratings] = await lookup; }
    finally { if (foreground === lookup) foreground = null; }
    // Some static hosts set Content-Encoding and fetch already decoded it.
    const header = new Uint8Array(bytes);
    if (header[0] === 31 && header[1] === 139) {
      if (typeof DecompressionStream === "undefined") return null;
      bytes = await new Response(new Response(bytes).body
        .pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
    }
    if (signal?.aborted || await digest(bytes) !== hash) return null;
    const rows = await new Response(bytes).json();
    if (!Array.isArray(rows) || rows.length !== count) return null;
    const exact = [], alternate = [];
    const call = fn.match(/^([A-Z]{3})(\d{1,5}[A-Z]?)$/);
    const alias = call && operatorAlias(index, call);
    for (const tuple of rows) {
      if (!Array.isArray(tuple) || tuple.length !== 9 || typeof tuple[8] !== "string") return null;
      if (tuple[0] === fn) exact.push(tuple);
      else if (tuple[0] === alias) alternate.push(tuple);
    }
    const selected = exact.length ? exact : alternate;
    if (signal?.aborted) return null;
    if (!selected.length) {
      // A checked group can contain no typed observations for a number whose
      // actual movements are in this same publication. Never infer a type.
      const number = [fn, alias].find(key => key &&
        [index.awaiting_aircraft, index.board_departures, index.board_cancellations].some(group =>
          Array.isArray(group?.[key]) && group[key].some(row => Array.isArray(row) &&
            row.length === 5 && row.every(v => typeof v === "string") && /^\d{4}-\d\d-\d\d$/.test(row[0]))));
      return number ? {number, records:new Store(), ratings} : null;
    }
    const records = [], leg_sources = {};
    for (const tuple of selected) {
      const row = tuple.slice(0, 8);
      if (!validRow(row)) return null;
      if (tuple[8]) leg_sources[records.length] = tuple[8];
      records.push(row);
    }
    return {number:records[0][0], records: Store.from({records, leg_sources}), ratings};
  }

  function operatorAlias(index, call) {
    const aliases = Object.entries(index.airline_icao || {}).filter(([iata, icao]) =>
      icao === call[1] && iata.length === 2);
    const airline = index.shared_operators?.[call[1]] || (aliases.length === 1 && aliases[0][0]);
    return airline ? airline + call[2] : null;
  }

  async function daily(current, info, offline, onUpdate = () => {}, onIndex, start) {
    const {days, ...data} = offline || start || await request("./data/index.json?t=" +
      (Date.parse(info?.generated_at_bjt) || Date.now()), 30000);
    if (!validHeader(data, current) || !Array.isArray(days) || !days.length
        || (info && (data.generated_at_bjt !== info.generated_at_bjt
          || data.cloud_status?.last_run_bjt !== info.last_run_bjt
          || data.stats.total_records !== info.records))) throw new Error("索引正在更新");
    let previous = "", total = 0;
    for (const {day, count, sha256} of days) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || day <= previous || !/^[a-f0-9]{64}$/.test(sha256)
          || !Number.isSafeInteger(count) || count < 1) throw new Error("日期索引无效");
      previous = day;
      total += count;
    }
    if (total !== data.stats.total_records) throw new Error("总记录数不符");
    if (!current && !offline && data.flight_groups) onIndex?.({...data});
    const old = new Map();
    if (packed(current)) {
      for (const p of current.records.parts) old.set(p.day, p);
    } else if (current) {
      // Migrate a single-file cache once. Preserve local row indices for sources.
      current.records.forEach((row, i) => {
        if (!old.has(row[1])) old.set(row[1], {records:[], leg_sources:{}});
        const part = old.get(row[1]);
        if (current.leg_sources?.[i]) part.leg_sources[part.records.length] = current.leg_sources[i];
        part.records.push(row);
      });
    }
    let cache;
    if (canPack) {
      try { cache = await caches.open(cacheName); } catch { /* CacheStorage optional */ }
    }
    const sync = new AbortController();
    async function load(dayInfo) {
      const {day, count, sha256} = dayInfo;
      const prior = old.get(day);
      if (prior?.sha256 === sha256 && prior.values.length === count * 7) return prior;
      let raw, fromDisk = false;
      if (prior?.records?.length === count) {
        const bytes = new TextEncoder().encode(JSON.stringify(prior));
        if (await digest(bytes) === sha256) raw = bytes;
      }
      if (!raw && cache) {
        try {
          const bytes = await (await cache.match(key(dayInfo)))?.arrayBuffer();
          if (bytes && await digest(bytes) === sha256) { raw = bytes; fromDisk = true; }
        } catch { /* Fetch the affected day when online. */ }
      }
      if (!raw) {
        if (offline) throw new Error("离线快照不完整");
        raw = await download(dayInfo, sync.signal);
      }
      const part = await new Response(raw).json();
      if (!Array.isArray(part?.records) || part.records.length !== count
          || !part.records.every(row => validRow(row) && row[1] === day)
          || !part.leg_sources || typeof part.leg_sources !== "object"
          || !Object.entries(part.leg_sources).every(([i,s]) =>
            /^(0|[1-9]\d*)$/.test(i) && +i < count && typeof s === "string"))
        throw new Error("航班数据或来源索引无效");
      const packedDay = canPack ? Store.pack(part, day, sha256) : part;
      if (cache && !fromDisk) {
        try { await cache.put(key(dayInfo), new Response(raw)); } catch { /* Still usable in memory. */ }
      }
      return packedDay;
    }
    // A new deployment can replace today's file while old dates download.
    // Fetch recent days first, keeping their original slots for the verified store.
    const parts = new Array(days.length);
    const parallel = canPack && !offline && !foreground && !(window.navigator?.deviceMemory <= 2) ? 3 : 2;
    let next = days.length, complete = 0, failed = false;
    async function worker() {
      while (!failed && next > 0) {
        const i = --next;
        try {
          parts[i] = await load(days[i]);
          if (!failed && !offline && !current) onUpdate("已核验 " + (++complete) + "/" + days.length + " 天");
        } catch (error) {
          failed = true;
          throw error;
        }
      }
    }
    // Only complete, matching scores can enter the offline cache. A small
    // response for one requested number never becomes a global score table.
    const tasks = Array.from({length:Math.min(days.length, parallel)}, worker);
    if (start) {
      const hash = data.ratings_sha256;
      tasks.push(request("./data/ratings.json?v=" + hash, 110000, true, "low", sync.signal)
        .then(raw => readRatings(raw, hash)).then(scores => { data.ratings = scores; }));
      delete data.ratings_sha256;
      delete data.rating_groups;
    }
    try { await Promise.all(tasks); }
    catch (error) {
      // A replaced manifest must stop its remaining transfers before fallback.
      failed = true;
      sync.abort();
      throw error;
    }
    if (canPack) {
      data.days = days;
      data.records = new Store(parts);
    } else {
      data.records = [];
      data.leg_sources = {};
      for (const part of parts) {
        for (const [i, source] of Object.entries(part.leg_sources)) {
          data.leg_sources[data.records.length + Number(i)] = source;
        }
        for (const row of part.records) data.records.push(row);
      }
    }
    if (!valid(data, current)) throw new Error("增量快照不完整");
    return data;
  }
  async function latest(current, checkOnly, onUpdate = () => {}, onIndex) {
    let info;
    if (current) {
      try {
        info = await request("./data/health.json?t=" + Date.now(), 15000);
      } catch (error) {
        if (checkOnly) throw error;
      }
    }
    const published = Date.parse(info?.generated_at_bjt);
    if (info) {
      if (!Number.isFinite(published)) throw new Error("无效发布时间");
      if (published < Date.parse(current.generated_at_bjt)) throw new Error("索引更新滞后");
      if (published === Date.parse(current.generated_at_bjt)) return null;
    }
    if ((!current && canPack) || (info?.daily_version === 1 && window.crypto?.subtle)) {
      onUpdate(current ? "同步中" : "首次加载中");
      if (!current && canPack && onIndex) {
        try {
          const start = await quick("./data/start.json?t=" + Date.now());
          if (start.rating_groups && /^[a-f0-9]{64}$/.test(start.ratings_sha256))
            return await daily(null, null, null, onUpdate, onIndex, start);
        } catch { /* Legacy deployment or transfer error. Retry with the full index. */ }
      }
      try { return await daily(current, info, null, onUpdate, onIndex); }
      catch { /* The site may have changed during download. Verify a complete snapshot. */ }
    }
    onUpdate(current ? "完整同步中" : "首次加载中");
    const data = await request(resource.href + "?t=" + Date.now(), 120000);
    if (!valid(data, current) || Date.parse(data.generated_at_bjt) < published
        || (data.generated_at_bjt === info?.generated_at_bjt && Number.isSafeInteger(info.records)
            && data.records.length !== info.records)) throw new Error("快照无效或版本较旧");
    return data;
  }
  return {latest, restore, persist, valid, byFlight, operatorAlias};
})();
