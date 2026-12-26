import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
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
  const window = {};
  vm.runInNewContext(source, {window, location:{href:"https://unit.example/air/"}, URL,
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
