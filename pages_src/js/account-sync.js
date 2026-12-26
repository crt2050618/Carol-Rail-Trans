// Private per-account snapshots and a persistent outbox. Never send an entire
// cached snapshot as a replacement for another device's lists.
window.AeroSync = (() => {
  const prefix = "aeropattern.lists.v2.";
  const tokenKey = "aeropattern_cloud_token";
  const status = text => document.getElementById("listStatus").textContent = text;
  const get = key => JSON.parse(localStorage.getItem(prefix + key) || "null");
  const put = (key, value) => localStorage.setItem(prefix + key, JSON.stringify(value));
  const expired = () => window.dispatchEvent(new Event("aero-session-expired"));
  const uuid = () => crypto.randomUUID();
  let session, display, timer, initial;
  function read(s) {
    return get("account." + s.user) || {revision:0, data:AeroLists.empty(), ops:[], backups:[]};
  }
  function show(s, record) {
    display(record.ops.reduce(AeroLists.apply, record.data));
    const pane = document.getElementById("listBackup");
    pane.hidden = !record.backups.length;
    pane.querySelector("p").textContent = record.backups.map((b,i) =>
      "第 " + (i+1) + " 次合并 · 收藏 " + (b.favorites.map(x => [x.fn,x.origin,x.destination].filter(Boolean).join(" ")).join("、") || "无") +
      " · 历史 " + (b.history.join("、") || "无")).join(" ｜ ");
  }
  function schedule(delay=900) {
    clearTimeout(timer);
    timer = setTimeout(sync, delay);
  }
  function current(s) {
    return s && s === session && s.token === localStorage.getItem(tokenKey);
  }
  async function sync() {
    const s = session;
    if (!current(s) || !s.base || s.busy || !navigator.onLine) return;
    s.busy = true;
    try {
      const ops = read(s).ops.slice(0,32);
      const res = await fetch(s.base + "/api/library", {
        method:"POST", cache:"no-store", signal:AbortSignal.timeout(12000),
        headers:{"Content-Type":"application/json", Authorization:"Bearer " + s.token},
        body:JSON.stringify({user:s.user,ops})
      });
      if (!current(s)) return;
      if (res.status === 401) return expired();
      if (!res.ok) throw Error();
      const result = await res.json();
      if (!current(s)) return;
      if (!result.ok || result.user !== s.user || !Number.isSafeInteger(result.revision) ||
          !Array.isArray(result.data?.favorites) || !Array.isArray(result.data?.history)) throw Error();
      const record = read(s);
      if (result.revision < record.revision) return;
      const sent = new Set(ops.map(op => op.id));
      record.ops = record.ops.filter(op => !sent.has(op.id));
      record.revision = result.revision;
      record.data = result.data;
      put("account." + s.user, record);
      show(s, record);
      status(record.ops.length ? "正在同步…" : "收藏和历史已同步");
      if (record.ops.length) schedule(100);
    } catch {
      if (current(s)) {
        status("同步暂停 · 已保留本机更改，将自动重试");
        schedule(60000);
      }
    } finally { s.busy = false; }
  }
  function connect(user, token, base) {
    if (!Number.isSafeInteger(user) || !token || token !== localStorage.getItem(tokenKey)) return;
    if (session?.token === token && session.user === user) {
      session.base = base;
      schedule(0);
      return;
    }
    const s = {user, token, base};
    try {
      const record = read(s);
      const guest = get("guest") || initial;
      if (guest.favorites.length || guest.history.length) {
        const normalized = AeroLists.apply(AeroLists.empty(), {kind:"import", ...guest});
        record.backups.push(guest);
        record.ops.push({kind:"import", ...normalized, id:uuid()});
      }
      // Save both the backup and pending import before retiring the guest view.
      // The two original v1 keys are left untouched.
      put("account." + user, record);
      put("guest", AeroLists.empty());
      put("last", {user, name:localStorage.getItem("aeropattern_cloud_user")});
      session = s;
      show(s, record);
      status(navigator.onLine ? "正在同步…" : "离线 · 联网后同步");
      schedule(0);
    } catch { status("本机存储不可用，未迁移收藏和历史"); }
  }
  function disconnect() {
    clearTimeout(timer);
    session = null;
    localStorage.removeItem(prefix + "last");
    document.getElementById("listBackup").hidden = true;
    document.querySelector("#listBackup p").textContent = "";
    display(get("guest") || initial);
    status("仅保存在本机 · 登录后自动合并");
  }
  function change(op) {
    const s = session;
    try {
      if (s) {
        if (!current(s)) return location.reload();
        const record = read(s);
        record.ops.push({...op, id:uuid()});
        put("account." + s.user, record);
        show(s, record);
        status(navigator.onLine ? "待同步…" : "离线 · 联网后同步");
        schedule();
      } else {
        const guest = AeroLists.apply(get("guest") || initial, op);
        put("guest", guest);
        display(guest);
      }
    } catch { status("存储空间不足，本次操作未保存"); return false; }
    return true;
  }
  function init(legacy, render) {
    initial = legacy;
    display = render;
    const last = get("last"), token = localStorage.getItem(tokenKey);
    if (last && token && last.name === localStorage.getItem("aeropattern_cloud_user"))
      connect(last.user, token, "");
    else display(get("guest") || initial);
    window.addEventListener("storage", event => {
      if (event.key === tokenKey || !event.key) return location.reload();
      if (session && event.key === prefix + "account." + session.user) show(session, read(session));
      if (!session && event.key === prefix + "guest") display(get("guest") || initial);
    });
    const resume = () => { if (session && !document.hidden) schedule(200); };
    window.addEventListener("online", resume);
    window.addEventListener("offline", () => { if (session) status("离线 · 联网后同步"); });
    document.addEventListener("visibilitychange", resume);
    setInterval(() => { if (!document.hidden && navigator.onLine && session) sync(); }, 120000);
  }
  return {init, connect, disconnect, change, get connected() {return !!session?.base;}, get signedIn() {return !!session;}};
})();
