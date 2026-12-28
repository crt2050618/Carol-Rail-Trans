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
