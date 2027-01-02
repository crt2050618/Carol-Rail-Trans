import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import {gzipSync} from "node:zlib";
import {createHash, webcrypto} from "node:crypto";
import {readFileSync} from "node:fs";

const source = readFileSync(new URL("../pages_src/js/snapshots.js", import.meta.url), "utf8");
const data = {
  schema_version:1, generated_at_bjt:"2026-12-25T14:00:00+08:00",
  cloud_status:{last_run_bjt:"2026-12-25T13:59:00+08:00"},
  stats:{total_records:1, top_aircraft:[]}, airports:{}, airlines:{}, aircraft_ref:{}, fleet:{},
  records:[["CA1519","2026-12-25","PEK","SHA","A359","B-1234","CA",1]]
};
function client(fetch) {
  const stored = new Map();
  const cache = {
    match: async url => stored.get(String(url))?.clone(),
    put: async (url, response) => stored.set(String(url), response)
  };
  const window = {crypto:webcrypto};
  vm.runInNewContext(source, {window, TextEncoder, location:{href:"https://unit.example/air/"}, URL,
    caches:{open:async()=>cache}, Response, AbortController, setTimeout, clearTimeout, fetch});
  return window.AeroSnapshots;
}

test("Reject incomplete, stale or misdirected public snapshots", async () => {
  const {valid} = client();
  assert(valid(data));
  for (const change of [{schema_version:2},{generated_at_bjt:"invalid"},{generated_at_bjt:"2025-01-01"},
    {records:[]},{records:[[]]},{records:[...data.records,...data.records]},
    {auth_api_base:"https://other.example"},{cloud_status:{last_run_bjt:"2025-01-01"}}]) {
    assert(!valid({...data,...change},data));
  }
});

test("Newer data survives an older browser tab and malformed updates", async () => {
  const api = client(async()=>Response.json({records:[]}));
  await api.persist(data);
  await api.persist({...data,generated_at_bjt:"2025-12-25"});
  await assert.rejects(api.latest(data,false));
  assert.deepEqual(await api.restore(),data);
});

test("Only download the bundle after a new publication", async () => {
  const calls = [];
  const next = {...data,generated_at_bjt:"2026-12-25T14:10:00+08:00"};
  const api = client(async url => {
    calls.push(url);
    return Response.json(calls.length===1 ? data : next);
  });
  assert.equal(await api.latest(data,true),null);
  assert.equal(calls.length,1);
  assert.deepEqual(await api.latest(data,true),next);
  assert.equal(calls.length,3);
  assert.match(calls[2],/\/air\/data\/bundle.json/);
});

function dailyFixture() {
  const row = data.records[0], yesterday = [...row], today = [...row];
  yesterday[1] = "2026-12-24";
  today[1] = "2026-12-26";
  const current = {...data, records:[yesterday,row], leg_sources:{"1":"airline_hna"},
    stats:{...data.stats,total_records:2}};
  const next = {...current,generated_at_bjt:"2026-12-26T00:06:00+08:00",
    records:[row,today],leg_sources:{"0":"airline_hna","1":"airport_ctu"}};
  const parts = next.records.map((r,i)=>({records:[r],leg_sources:{"0":next.leg_sources[i]}}));
  const {records, leg_sources, ...meta} = next;
  const index = {...meta,days:parts.map(p=>({day:p.records[0][1],count:1,
    sha256:createHash("sha256").update(JSON.stringify(p)).digest("hex")}))};
  const health = {daily_version:1,generated_at_bjt:next.generated_at_bjt,
    last_run_bjt:next.cloud_status.last_run_bjt,records:2};
  return {current,next,parts,index,health};
}

function startFixture() {
  const {index, parts, next} = dailyFixture();
  const rows = next.records.map((r,i) => [...r, next.leg_sources[i]]);
  const sha = obj => createHash("sha256").update(JSON.stringify(obj)).digest("hex");
  const group = {"CA1519|PEK|SHA":{7:[98,"S",99]}};
  const all = {...group, "3U8244|KMG|CGO":{9:[85,"A",80]}};
  const start = {...index, flight_groups:{ef:[rows.length,sha(rows)]},
    ratings_sha256:sha(all),rating_groups:{ef:sha(group)}};
  function respond(url) {
    if (url.includes("/start.json")) return Response.json(start);
    if (url.includes("/index.json")) return Response.json({...index, ratings:all});
    if (url.includes("/flights/")) return Response.json(rows);
    if (url.includes("/ratings/")) return Response.json(group);
    if (url.includes("/ratings.json")) return Response.json(all);
    const i = index.days.findIndex(d=>url.includes(d.day));
    if (i < 0) throw Error("unexpected URL");
    return Response.json(parts[i]);
  }
  return {all, group, start, respond};
}

test("a confirmed arrival without a model can be searched during initial sync", async () => {
  const {start, respond} = startFixture();
  const index = {...start, airline_icao:{TV:"TBA"},
    awaiting_aircraft:{TV1519:[["2026-12-25","LXA","MIG","07:05","08:52"]]}};
  const {api,space} = modernClient(respond);
  for (const lookup of ["TV1519","TBA1519"]) {
    const result = await api.byFlight(index,lookup);
    assert.equal(result.number,"TV1519");
    assert.equal(result.records.length,0);
    assert(!api.valid(result));
  }
  assert.equal(await api.byFlight({...index, awaiting_aircraft:{TV1519:[]}},"TV1519"),null);
  const departed = {...index, awaiting_aircraft:{},
    board_departures:{TV1519:[["2026-12-25","LXA","MIG","07:05","07:40"]]}};
  const result = await api.byFlight(departed, "TBA1519");
  assert.equal(result.number, "TV1519");
  assert.equal(result.records.length, 0);
  assert.equal(await api.byFlight({...index, flight_groups:{}},"TV1519"),null);
  assert.equal(await api.byFlight(index,"CZ1519"),null);
  const cancelled = {...start, airline_icao:{CZ:"CSN"},
    board_cancellations:{CZ1519:[["2026-12-25","URC","KHG","08:00","09:00"]]}};
  const notice = await api.byFlight(cancelled,"CSN1519");
  assert.equal(notice.number, "CZ1519");
  assert.equal(notice.records.length, 0);
  assert(!api.valid(notice));
  assert.equal(space.size,0);
});

test("retry a transient small public lookup once and prioritize it over background data", async () => {
  const {start, respond} = startFixture();
  const called = new Map();
  const {api} = modernClient(async (url,options) => {
    const path = url.split("?")[0];
    called.set(path,1+(called.get(path) || 0));
    if (/start\.json|\/flights\/|\/ratings\//.test(path)) {
      assert.equal(options.priority,"high");
      if (called.get(path) === 1) {
        if (path.includes("/ratings/")) throw new TypeError("offline");
        return new Response("", {status:503});
      }
    } else if (/\/days\/|ratings\.json/.test(path)) assert.equal(options.priority,"low");
    return respond(url);
  });
  const full = await api.latest(null,false,undefined,()=>{});
  assert.equal(full.records.length,2);
  const view = await api.byFlight(start, "CA1519");
  assert.equal(view.records.length,2);
  for (const path of ["start.json","flights/ef.json.gz","ratings/ef.json"]) {
    assert.equal(called.get("./data/"+path),2);
  }
  assert(!called.has("./data/index.json"));
});

test("do not automatically retry denied, missing or throttled lookups or obsolete queries", async () => {
  const {start,respond} = startFixture();
  for (const status of [403,404,429,503,"cancel"]) {
    let attempts = 0;
    const controller = new AbortController();
    const {api} = modernClient(async url=>{
      if (!url.includes("/flights/")) return respond(url);
      attempts++;
      if (status === "cancel") {
        controller.abort();
        throw new TypeError("aborted");
      }
      return new Response("",{status,headers:status===503?{"Retry-After":"60"}:{}});
    });
    await assert.rejects(api.byFlight(start, "CA1519", controller.signal));
    assert.equal(attempts,1);
  }
});

test("cold history loads ahead of bulk transfers even when fetch priority is ignored", async () => {
  for (const failed of [false, true]) {
    const {respond} = startFixture();
    const bulk = [];
    let release, lookup;
    const gate = new Promise(resolve => { release = resolve; });
    const {api} = modernClient(async url => {
      if (/\/days\/|\/ratings\.json/.test(url)) bulk.push(url);
      if (url.includes("/flights/")) {
        await gate;
        if (failed) return new Response("", {status:404});
      }
      return respond(url);
    });
    const full = api.latest(null, false, undefined, index => {
      lookup = api.byFlight(index, "CA1519");
    });
    await new Promise(resolve => setImmediate(resolve));
    try {
      assert.ok(lookup);
      assert.deepEqual(bulk, []);
    } finally { release(); }
    if (failed) await assert.rejects(lookup, /HTTP 404/);
    else assert.equal((await lookup).records.length, 2);
    assert.equal((await full).records.length, 2);
    assert.equal(bulk.length, 3);
  }
});

test("a cold app shows the collector status without treating the index as synced history", async () => {
  const nodes = new Map();
  function element(id) {
    if (!nodes.has(id)) nodes.set(id, {addEventListener() {}, setAttribute() {}, style: {}});
    return nodes.get(id);
  }
  const document = {
    documentElement: element("root"), getElementById: element, querySelector: element,
    querySelectorAll: () => [], addEventListener(name, fn) { this[name] = fn; }
  };
  let header, saves = 0;
  const ctx = {
    document, location: {search: ""}, URLSearchParams,
    localStorage: {getItem: () => null, setItem() {}},
    setInterval() {}, clearTimeout, addEventListener() {}, AeroFlightStore: class {},
    AeroLibrary: {init() {}, latest: () => "", westernBrief: summary => summary?.day || ""},
    AeroSnapshots: {
      restore: async () => null,
      latest(current, check, progress, onIndex) {
        header = onIndex;
        return new Promise(() => {}); // Simulate a slow day download.
      },
      persist() { saves++; }
    }
  };
  ctx.window = ctx;
  vm.runInNewContext(readFileSync(new URL("../pages_src/js/pages_app.js", import.meta.url), "utf8"), ctx);
  document.DOMContentLoaded();
  await new Promise(resolve => setImmediate(resolve));
  header({cloud_status: {last_run_bjt: "2027-01-01T16:05:00Z", western_today: {day: "2027-01-02"}}});
  assert.match(element("cloudRunTime").textContent, /01-02 00:05.*尚未同步完成/);
  assert.equal(element("westernStatus").textContent, "2027-01-02");
  assert.equal(element("westernStatus").hidden, false);
  header({cloud_status: {}});
  assert.equal(element("westernStatus").hidden, true);
  assert.match(element("cloudRunTime").textContent, /时间未知/);
  assert.equal(element("cloudKpiGrid").innerHTML, undefined);
  assert.equal(saves, 0);
});

test("a stalled single-number lookup cannot stop whole-day verification", async () => {
  const {respond} = startFixture();
  let lookup, release, waits = 0;
  const gate = new Promise(resolve => { release = resolve; });
  const {api} = modernClient(async url => {
    if (url.includes("/flights/")) await gate;
    return respond(url);
  }, new Map(), false, (fn, ms) => {
    if (ms !== 8000) return setTimeout(fn, ms);
    waits++;
    return setTimeout(fn, 0);
  });
  try {
    const full = await api.latest(null, false, undefined, index => {
      lookup = api.byFlight(index, "CA1519");
    });
    assert.equal(full.records.length, 2);
    assert.equal(waits, 3);
  } finally { release(); }
  assert.equal((await lookup).number, "CA1519");
});

test("a cold query receives only its scores before the complete ratings are cached", async () => {
  const {all, group, respond} = startFixture();
  let resume, ready;
  const blocked = new Promise(r=>resume=r);
  const first = new Promise(r=>ready=r);
  const {api, space} = modernClient(async url=>{
    if (url.includes("/ratings.json")) await blocked;
    return respond(url);
  });
  const complete = api.latest(null, false, undefined, ready);
  const start = await first;
  try {
    assert.equal(start.ratings, undefined);
    const view = await api.byFlight(start, "CA1519");
    assert.equal(view.records.length,2);
    assert.deepEqual(view.ratings, group);
    assert(!api.valid(view));
    assert(![...space.keys()].some(url=>url.includes("index.json")));
  } finally { resume(); }
  const bundle = await complete;
  assert.deepEqual(bundle.ratings, all);
  assert.equal(bundle.rating_groups, undefined);
  assert.equal(bundle.ratings_sha256, undefined);
  await api.persist(bundle);
  const offline = await modernClient(async()=>{throw Error("offline")}, space).api.restore();
  assert.deepEqual(offline.ratings, all);
});

test("a stale rating group cannot be used and missing groups cannot show unrated results", async () => {
  const {start, respond} = startFixture();
  const {api} = modernClient(async url=>url.includes("/ratings/") ? Response.json({}) : respond(url));
  await assert.rejects(api.byFlight(start, "CA1519"), /校验失败/);
  assert.equal(await api.byFlight({...start,rating_groups:{}}, "CA1519"), null);
});

test("incomplete startup metadata or mixed releases return to the verified full index", async () => {
  for (const path of ["/start.json","/ratings.json"]) {
    const {all, respond} = startFixture();
    const calls = [];
    const {api} = modernClient(async url=>{
      calls.push(url);
      return url.includes(path) ? Response.json({}) : respond(url);
    });
    const result = await api.latest(null, false, undefined, ()=>{});
    assert.deepEqual(result.ratings, all);
    assert(calls.some(url=>url.includes("index.json")));
    assert(!calls.some(url=>url.includes("bundle.json")));
  }
});

test("A manual refresh replaces changed days, reindexes sources and drops only expired days", async () => {
  const {current,next,parts,index,health} = dailyFixture();
  const calls = [];
  const api = client(async url=>{
    calls.push(url.split("?")[0]);
    return Response.json([health,index,parts[1],health][calls.length-1]);
  });
  const updated = await api.latest(current,false);
  assert.deepEqual(JSON.parse(JSON.stringify(updated)),next);
  assert.equal(await api.latest(updated,false),null);
  assert.deepEqual(calls,["./data/health.json","./data/index.json","./data/days/2026-12-26.json","./data/health.json"]);
  assert.equal(current.records[0][1],"2026-12-24");
});

test("An interrupted update or stale fallback cannot replace the last good cache", async () => {
  const {current,next,parts,index,health} = dailyFixture();
  for (const bad of [{...parts[1],leg_sources:{}},null]) {
    const replies = [health,index,bad,current,health,index,bad,next];
    const api = client(async () => {
      const value = replies.shift();
      if (!value) throw new Error("connection interrupted");
      return Response.json(value);
    });
    await api.persist(current);
    await assert.rejects(api.latest(current,true));
    assert.deepEqual(await api.restore(),current);
    assert.deepEqual(await api.latest(current,true),next);
  }
});

test("A historical correction is fetched even when row counts stay unchanged", async () => {
  const {next,parts,index,health} = dailyFixture();
  const current = {...next,generated_at_bjt:data.generated_at_bjt,leg_sources:{...next.leg_sources,0:"airport_hyn"}};
  const replies = [health,index,parts[0]];
  const api = client(async () => Response.json(replies.shift()));
  assert.deepEqual(JSON.parse(JSON.stringify(await api.latest(current,true))),next);
  assert.equal(replies.length,0);
});

const storeCode = readFileSync(new URL("../pages_src/js/flight-store.js", import.meta.url), "utf8");
function modernClient(fetch, space = new Map(), refuse = false, timer = setTimeout) {
  const cache = {
    match: async url => space.get(String(url))?.clone(),
    keys: async () => [...space.keys()].map(url => ({url})),
    delete: async url => space.delete(String(url)),
    put: async (url, response) => {
      if (refuse) throw Error("quota");
      space.set(String(url), response);
    }
  };
  const window = {crypto:webcrypto};
  const env = {window, DecompressionStream, TextEncoder, location:{href:"https://unit.example/air/?flight=CA1519"}, URL,
    caches:{open:async()=>cache}, Response, AbortController, setTimeout:timer, clearTimeout, fetch};
  vm.runInNewContext(storeCode + "\n" + source, env);
  return {api:window.AeroSnapshots, Store:window.AeroFlightStore, space};
}

test("isolated cold flight history includes all dates and stopovers, never unrelated rows", async () => {
  const records = [
    ["CA1519","2026-12-25","PEK","SHA","A359","B-1234","CA",1,"adsb_trace"],
    ["MU1519","2026-12-25","PEK","SHA","A320","B-4321","MU",0,""],
    ["CA1519","2026-12-26","PEK","SHA","A320","B-5678","CA",0,"radar_segment"],
    ["CA1519","2026-12-26","SHA","XMN","A321","B-5679","CA",0,"airport_xmn"]
  ];
  const bytes = JSON.stringify(records);
  const hash = createHash("sha256").update(bytes).digest("hex");
  const index = {...data, stats:{total_records:4}, airline_icao:{CA:"CCA"}, flight_groups:{ef:[4,hash]}};
  for (const payload of [bytes, gzipSync(bytes)]) {
    const {api,space} = modernClient(async url => {
      assert.equal(url, "./data/flights/ef.json.gz?v=" + hash);
      return new Response(payload);
    });
    for (const q of ["CA1519","CCA1519"]) {
      const result = await api.byFlight(index, q);
      assert.equal(result.number, "CA1519");
      assert.deepEqual(Array.from(result.records.select(() => true), r => r.source),
        ["adsb_trace","radar_segment","airport_xmn"]);
      assert(!api.valid(result));
      assert.equal(space.size, 0);
    }
    assert.equal(await api.byFlight(index, "ZZ1519"), null);
    assert.equal(await api.byFlight(index, "../CA1519"), null);
    assert.equal(await api.byFlight(index, "CA1519", AbortSignal.abort()), null);
  }
});

test("corrupt or incomplete flight group cannot become a partial result", async () => {
  const rows = [[...data.records[0], "adsb_lol"]];
  const sha = createHash("sha256").update(JSON.stringify(rows)).digest("hex");
  const {api} = modernClient(async () => Response.json(rows));
  for (const entry of [[1,"0".repeat(64)],[2,sha],[1,"wrong"]]) {
    assert.equal(await api.byFlight({...data, flight_groups:{ef:entry}}, "CA1519"), null);
  }
  assert.equal(await api.byFlight(data, "CA1519"), null);
});

test("preserve exact alphanumeric callsigns instead of fabricating aliases", async () => {
  const name = "FIN7PA";
  const key = [...name].reduce((n,c)=>(31*n+c.charCodeAt(0))%256,0).toString(16).padStart(2,"0");
  const rows = [[name,...data.records[0].slice(1),""]];
  const sha = createHash("sha256").update(JSON.stringify(rows)).digest("hex");
  const {api} = modernClient(async () => Response.json(rows));
  const result = await api.byFlight({...data, flight_groups:{[key]:[1,sha]}}, name);
  assert.equal(result.number, name);
  assert.equal(result.records.length, 1);
});

test("Column transport reuses the original digest, preserving order, leading zeros, flags and sources", async () => {
  const {index} = dailyFixture();
  const ns = [1519, "9I001", 0, -918, "9I53A", "TBA907", -502];
  const flights = ["CA1519","9I001","CA1519","STA601","9I53A","TBA907","8L99"];
  const airlines = ["CA","9I","CA","STA","9I","TV","8L"];
  const all = index.days.map((info, pos) => {
    const records = flights.map((n,i)=>[n,info.day,i?"LXA":"","CTU","A359","B-1234",airlines[i],i%2]);
    const leg_sources = {2:"airport_ctu",4:"adsb_trace"};
    info.columns = 1;
    info.count = records.length;
    info.sha256 = createHash("sha256").update(JSON.stringify({records,leg_sources})).digest("hex");
    return [ns, ...[2,3,4,5,6,7].map(k=>records.map(row=>row[k])), records.map((_,i)=>leg_sources[i]||"")];
  });
  index.stats.total_records = flights.length * 2;
  const calls = [], progress = [];
  const {api,space} = modernClient(async url=>{
    if (url.includes("index.json")) return Response.json(index);
    calls.push(url);
    const i = index.days.findIndex(d=>url.includes(d.day));
    if (i === 0) await new Promise(resolve=>setTimeout(resolve, 10));
    return Response.json(all[i]);
  });
  const first = await api.latest(null,false,s=>progress.push(s));
  assert.equal(calls.length,2);
  assert(calls.every(url=>url.includes(".cols.json")));
  assert.match(progress.at(-1),/2\/2/);
  await api.persist(first);
  const restored = await modernClient(async()=>{throw Error("offline")},space).api.restore();
  for (const sample of [first, restored]) {
    const rows = sample.records.select(()=>true);
    assert.deepEqual(Array.from(rows,r=>r.flight_no),flights.concat(flights));
    assert.equal(rows[0].flight_date,index.days[0].day);
    assert.equal(rows[0].origin,"");
    assert.equal(rows[1].is_widebody,true);
    assert.equal(rows[2].source,"airport_ctu");
    assert.equal(rows.at(-3).source,"adsb_trace");
  }
});

test("Damaged or unavailable columns fall back to the same verified date only", async () => {
  for (const failure of ["offline","shape","hash","bad delta","bad source"]) {
    const {parts,index} = dailyFixture();
    index.days[0].columns = 1;
    const calls = [];
    const {api} = modernClient(async url=>{
      if (url.includes("index.json")) return Response.json(index);
      calls.push(url);
      if (url.includes(".cols.json")) {
        if (failure==="offline") throw Error("offline");
        if (failure==="shape") return Response.json([[123]]);
        return Response.json([[failure==="bad delta"?-1:1519],["PEK"],["SHA"],["A359"],
          [failure==="hash"?"B-9999":"B-1234"],["CA"],[1],[failure==="bad source"?null:"airline_hna"]]);
      }
      return Response.json(parts[index.days.findIndex(d=>url.includes(d.day))]);
    });
    const first = await api.latest(null,false);
    assert.equal(calls.length,3);
    assert(!calls.some(url=>url.includes("bundle.json")));
    assert.equal(first.records.select(()=>true)[0].registration,"B-1234");
  }
});

test("Store round-trips source, widebody bit, order and day restrictions across both widths", () => {
  const {Store} = modernClient();
  const {current} = dailyFixture();
  const store = Store.from(current);
  assert.equal(store.length, 2);
  assert.equal(store.parts[0].values.BYTES_PER_ELEMENT, 2);
  const record = store.select(fn => fn === "CA1519", "2026-12-25", "2026-12-25");
  assert.equal(record.length,1);
  assert.deepEqual({...record[0]}, {flight_no:"CA1519", flight_date:"2026-12-25",
    origin:"PEK",destination:"SHA",actual_aircraft:"A359",registration:"B-1234",
    airline_iata:"CA",is_widebody:true,source:"airline_hna"});
  const rows = Array.from({length:33000}, (_,i) => ["P"+i, "2026-12-25", "PEK", "SHA", "C208", "N"+i, "QQ", 0]);
  const many = Store.from({records:rows, leg_sources:{32999:"adsb_fi"}});
  assert.equal(many.parts[0].values.BYTES_PER_ELEMENT, 4);
  const last = many.select((n, o, d, r) => o === "PEK" && d === "SHA" && r === "N32999");
  assert.equal(last[0].source,"adsb_fi");
  assert.equal(last[0].is_widebody,false);
  const reverse = [];
  many.forEach(n => { if (reverse.length < 2) reverse.push(n); }, true);
  assert.deepEqual(reverse, ["P32999","P32998"]);
});

test("fetch changing days first across a deployment, retain date order and refresh the changed day", async () => {
  const {index} = dailyFixture();
  const parts = Array.from({length:6}, (_, i) => {
    const row = [...data.records[0]];
    row[1] = "2026-12-" + (21+i);
    row[5] = "B-100" + i;
    return {records:[row], leg_sources:{"0":i === 5 ? "airline_tv" : "adsb_trace"}};
  });
  const digest = part => createHash("sha256").update(JSON.stringify(part)).digest("hex");
  index.days = parts.map(p=>({day:p.records[0][1],count:1,sha256:digest(p)}));
  index.stats.total_records = parts.length;
  const calls = [];
  const {api,space} = modernClient(async url => {
    if (url.includes("index.json")) return Response.json(index);
    if (url.includes("health.json")) return Response.json({daily_version:1,generated_at_bjt:index.generated_at_bjt,
      last_run_bjt:index.cloud_status.last_run_bjt,records:parts.length});
    const i = index.days.findIndex(d=>url.includes(d.day));
    assert(i >= 0, "no monolithic fallback");
    calls.push(i);
    // Pages replaces the file under the same path while older days are in flight.
    if (calls.length === 4) {
      parts[5].records[0][5] = "B-2005";
      index.days[5].sha256 = digest(parts[5]);
      index.generated_at_bjt = "2026-12-26T00:16:00+08:00";
    }
    return Response.json(parts[i]);
  });
  const first = await api.latest(null,false);
  assert.deepEqual(calls.slice(0,3).sort(),[3,4,5]);
  assert.equal(calls.length,6);
  assert.equal(first.generated_at_bjt,"2026-12-26T00:06:00+08:00");
  assert.deepEqual(Array.from(first.records.select(()=>true),r=>r.registration),
    ["B-1000","B-1001","B-1002","B-1003","B-1004","B-1005"]);
  await api.persist(first);
  const updated = await api.latest(first,true);
  assert.deepEqual(calls.slice(6),[5]);
  assert.equal(updated.records.parts[0],first.records.parts[0]);
  await api.persist(updated);
  const offline = modernClient(async()=>{throw Error("offline");},space);
  const last = (await offline.api.restore()).records.select(()=>true).at(-1);
  assert.equal(last.registration,"B-2005");
  assert.equal(last.source,"airline_tv");
});

test("First install and offline restore verify complete days and transfer only a corrected part", async () => {
  const {parts, index} = dailyFixture();
  const calls = [];
  const fetch = async url => {
    calls.push(url);
    if (url.includes("index.json")) return Response.json(index);
    if (url.includes("health.json")) return Response.json({daily_version:1,generated_at_bjt:index.generated_at_bjt,
      last_run_bjt:index.cloud_status.last_run_bjt,records:2});
    const i = index.days.findIndex(d=>url.includes(d.day));
    assert(i >= 0);
    return Response.json(parts[i]);
  };
  const {api, space} = modernClient(fetch);
  const first = await api.latest(null,false);
  assert(api.valid(first));
  assert.equal(calls.length,3);
  assert(!calls.some(url=>url.includes("bundle.json")));
  await api.persist(first);
  const offline = modernClient(async () => {throw Error("offline")},space);
  const restored = await offline.api.restore();
  assert.equal(restored.records.select(() => true)[1].source,"airport_ctu");
  assert.equal(space.size,3);
  calls.length = 0;
  index.generated_at_bjt = "2026-12-26T00:25:00+08:00";
  parts[0].leg_sources[0] = "adsb_fi";
  index.days[0].sha256 = createHash("sha256").update(JSON.stringify(parts[0])).digest("hex");
  const corrected = await api.latest(first,true);
  assert.equal(corrected.records.select(()=>true)[0].source,"adsb_fi");
  assert.equal(first.records.select(()=>true)[0].source,"airline_hna");
  assert.equal(corrected.records.parts[1],first.records.parts[1]);
  assert.equal(calls.length,3);
  assert.match(calls[2],/days\/2026-12-25/);
  await api.persist(corrected);
  await api.persist(first);
  assert.equal(space.size,3);
  assert.equal((await offline.api.restore()).generated_at_bjt,index.generated_at_bjt);
});

test("An incomplete, broken or misdirected daily update cannot replace a valid archive", async () => {
  for (const change of ["cut", "wrong day", "bad index", "bad source", "bad hash", "wrong auth"]) {
    const {index,parts} = dailyFixture();
    let changed = false;
    const {api,space} = modernClient(async url=>{
      if (url.includes("index.json")) return Response.json(index);
      if (url.includes("health.json")) return Response.json({daily_version:1, generated_at_bjt:index.generated_at_bjt,
        last_run_bjt:index.cloud_status.last_run_bjt,records:2});
      if (url.includes("bundle.json")) throw Error("offline");
      const i = index.days.findIndex(d=>url.includes(d.day));
      if (changed && change==="cut" && i===1) throw Error("offline");
      return Response.json(parts[i]);
    });
    const initial = await api.latest(null,false);
    await api.persist(initial);
    changed = true;
    index.generated_at_bjt = "2026-12-26T01:00:00+08:00";
    parts[1].records[0][5] = "B-2000";
    if (change==="wrong day") parts[1].records[0][1] = "2026-12-24";
    if (change==="bad source") parts[1].leg_sources[1] = "adsb_lol";
    if (change==="bad index") index.days[0].count = 3;
    if (change==="wrong auth") index.auth_api_base = "https://wrong.invalid";
    index.days[1].sha256 = change==="bad hash" ? "0".repeat(64) :
      createHash("sha256").update(JSON.stringify(parts[1])).digest("hex");
    await assert.rejects(api.latest(initial,true));
    assert.equal((await api.restore()).generated_at_bjt,initial.generated_at_bjt);
    const day = [...space.keys()].find(k=>k.includes("days/"));
    space.set(day,Response.json(parts[1]));
    assert.equal(await api.restore(),null);
  }
});

test("A legacy v1 cache migrates without re-downloading unchanged history and survives quota failure", async () => {
  const {current,parts,index,health} = dailyFixture();
  const replies = [health,index,parts[1]];
  const {api,space} = modernClient(async()=>Response.json(replies.shift()));
  await api.persist(current);
  const restored = await api.restore();
  assert.equal(restored.records[0][1],"2026-12-24");
  const next = await api.latest(restored,true);
  assert.equal(next.records.length,2);
  assert.equal(replies.length,0);
  await api.persist(next);
  assert(![...space.keys()].some(url=>url.includes("bundle.json")));
  assert.equal((await api.restore()).records.select(()=>true)[0].source,"airline_hna");
  const denied = modernClient(async url=>Response.json(url.includes("index") ? index :
    parts[url.includes("2026-12-25") ? 0 : 1]), new Map(), true);
  const live = await denied.api.latest(null,false);
  assert.equal(live.records.length,2);
  await denied.api.persist(live);
  assert.equal(denied.space.size,0);
});
