import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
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
function modernClient(fetch, space = new Map(), refuse = false) {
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
  const env = {window, TextEncoder, location:{href:"https://unit.example/air/?flight=CA1519"}, URL,
    caches:{open:async()=>cache}, Response, AbortController, setTimeout, clearTimeout, fetch};
  vm.runInNewContext(storeCode + "\n" + source, env);
  return {api:window.AeroSnapshots, Store:window.AeroFlightStore, space};
}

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
