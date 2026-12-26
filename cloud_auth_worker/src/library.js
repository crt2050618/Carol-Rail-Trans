import "../../pages_src/js/list-ops.js";

export async function syncLibrary(request, env, userId, encrypt, decrypt, respond) {
  if (Number(request.headers.get("Content-Length")) > 32768) return respond({ok:false}, 413);
  const text = await request.text();
  if (text.length > 32768) return respond({ok:false}, 413);
  const body = JSON.parse(text);
  if (body?.user !== userId || !Array.isArray(body.ops) || body.ops.length > 32)
    return respond({ok:false}, 400);
  // Retry on concurrent writes. No updates to the API key vault, even on decryption errors.
  for (let attempt = 0; attempt < 4; attempt++) {
    const row = await env.DB.prepare("SELECT * FROM user_library WHERE user_id=?").bind(userId).first();
    let revision = row?.revision || 0;
    const secret = env.VAULT_SECRET + "/library/v1/" + userId;
    const state = row ? await decrypt(row.encrypted_payload, row.iv, secret)
      : {data:AeroLists.empty(), seen:[]};
    let changed = false;
    for (const op of body.ops) {
      if (typeof op?.id !== "string" || !/^[a-z0-9-]{16,64}$/.test(op.id)) return respond({ok:false},400);
      if (state.seen.includes(op.id)) continue;
      try { state.data = AeroLists.apply(state.data, op); }
      catch { return respond({ok:false},400); }
      state.seen.push(op.id);
      changed = true;
    }
    if (changed) {
      state.seen = state.seen.slice(-256);
      const enc = await encrypt(state, secret);
      const result = row
        ? await env.DB.prepare("UPDATE user_library SET revision=revision+1, encrypted_payload=?, iv=? WHERE user_id=? AND revision=?")
            .bind(enc.encrypted_payload, enc.iv, userId, revision).run()
        : await env.DB.prepare("INSERT OR IGNORE INTO user_library(user_id, revision, encrypted_payload, iv) VALUES (?,1,?,?)")
            .bind(userId, enc.encrypted_payload, enc.iv).run();
      if (!result.meta.changes) continue;
      revision++;
    }
    return respond({ok:true, user:userId, revision, data:state.data});
  }
  return respond({ok:false},409);
}
