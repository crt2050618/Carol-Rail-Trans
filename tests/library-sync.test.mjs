import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
import {DatabaseSync} from "node:sqlite";
import worker from "../cloud_auth_worker/src/index.js";

const db = new DatabaseSync(":memory:");
for (const file of ["schema.sql","library.sql","library.sql"])
  db.exec(readFileSync(new URL("../cloud_auth_worker/"+file, import.meta.url),"utf8"));
const env = {
  JWT_SECRET: crypto.randomUUID(), VAULT_SECRET: crypto.randomUUID(),
  DB:{prepare(sql) {
    const stmt = db.prepare(sql);
    return {bind(...args) { return {
      first:async()=>stmt.get(...args),
      run:async()=>{const r=stmt.run(...args);return {meta:{changes:r.changes,last_row_id:r.lastInsertRowid}};}
    }; }};
  }}
};
const post=(path,body,token="")=>worker.fetch(new Request("https://test/api/"+path,{
  method:"POST",body:JSON.stringify(body),headers:token?{Authorization:"Bearer "+token}:{}
}),env);
async function account() {
  const res=await post("auth/register",{username:crypto.randomUUID().slice(0,12),password:"A1"+crypto.randomUUID().slice(0,10)});
  const {user,token}=await res.json();
  return {id:user.id,send:(ops=[],id=user.id)=>post("library",{user:id,ops},token)};
}
const op=(kind,fields)=>({kind,id:crypto.randomUUID(),...fields});
const add=fn=>op("add",{item:{fn}});
const read=async(a,ops)=>{const resp=await a.send(ops);assert.equal(resp.status,200);return resp.json();};

test("account isolation, no guest writes, validated flight-only data, encrypted at rest",async()=>{
  const a=await account(), b=await account();
  assert.equal((await post("library",{})).status,401);
  assert.equal((await a.send([add("CA1519")],b.id)).status,400);
  assert.equal((await a.send([add("<bad>")])).status,400);
  await read(a,[add("CA1519")]);
  assert.deepEqual((await read(b)).data,AeroLists.empty());
  assert.equal(db.prepare("SELECT encrypted_payload FROM user_library WHERE user_id=?").get(a.id).encrypted_payload.includes("CA1519"),false);
  assert.equal(db.prepare("SELECT count(*) n FROM user_vault").get().n,0);
});
test("concurrent devices, stale retry and explicit deletion do not overwrite each other",async()=>{
  const a=await account(), first=add("CA1111");
  await Promise.all([read(a,[first]),read(a,[add("MU2222")])]);
  assert.equal((await read(a)).data.favorites.length,2);
  await read(a,[op("remove",{item:first.item})]);
  const d=await read(a,[first]);
  assert.deepEqual(d.data.favorites,[{fn:"MU2222"}]);
  assert.equal(d.revision,3);
  db.prepare("UPDATE user_library SET encrypted_payload='broken' WHERE user_id=?").run(a.id);
  assert.equal((await a.send([add("MU3333")])).status,503);
  assert.equal(db.prepare("SELECT revision FROM user_library WHERE user_id=?").get(a.id).revision,3);
});
test("merge leg, preserve order and enforce 30/25, clear only known history",async()=>{
  const a=await account();
  const legacy=op("import",{favorites:[{fn:"3U6352",origin:"HAK",destination:"TSN"}],history:["CA1111"]});
  await read(a,[legacy]);
  const merged=await read(a,[op("import",{favorites:[{fn:"3U6352"}],history:["CA1111","CA2222"]})]);
  assert.equal(merged.data.favorites[0].origin,"HAK");
  const cleared=await read(a,[op("forget",{items:["CA1111"]})]);
  assert.deepEqual(cleared.data.history,["CA2222"]);
  await read(a,Array.from({length:31},(_,i)=>add("CZ"+(1000+i))));
  const end=await read(a,Array.from({length:30},(_,i)=>op("search",{fn:"CA"+(1000+i)})));
  assert.equal(end.data.favorites.length,30);
  assert.equal(end.data.history.length,25);
  assert.equal(end.data.history[0],"CA1029");
});
