// Replaced with the exact public shell list by build_pages.py.
const shell = /* SHELL */ [];
const prefix = "aeropattern-shell-";
const name = prefix + "SHELL_VERSION";
const assets = new Set(shell.map(file => new URL(file, self.registration.scope).href));

self.addEventListener("install", event => {
  event.waitUntil((async () => {
    const cache = await caches.open(name);
    await cache.addAll([...assets].map(url => new Request(url, {cache:"reload"})));
    await self.skipWaiting();
  })());
});
self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const old = (await caches.keys()).filter(k => k.startsWith(prefix) && k !== name);
    await Promise.all(old.map(k => caches.delete(k)));
    await self.clients.claim();
  })());
});
self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET" || req.headers.has("Authorization")) return;
  const url = new URL(req.url);
  if (req.mode === "navigate") url.search = "";
  if (!assets.has(url.href)) return;
  event.respondWith((async () => {
    try {
      const online = await fetch(req, {cache:"no-cache"});
      if (online.ok) return online;
    } catch {}
    return (await (await caches.open(name)).match(url.href)) || Response.error();
  })());
});
