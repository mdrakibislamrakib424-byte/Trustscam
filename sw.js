/* TRUSTSCAN service worker: the page opens offline, data is always fetched fresh when online. */
const CACHE = "trustscan-v8";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;         // never touch other sites
  const networkFirst = req.mode === "navigate" || url.pathname.includes("/data/") || url.pathname.endsWith("/config.js") || url.pathname.endsWith("/community.js") || url.pathname.endsWith("/ui.js") || url.pathname.endsWith("/theme.css") || url.pathname.includes("/icons/");
  if (networkFirst) {
    e.respondWith(fetch(req).then((res) => {
      const copy = res.clone();
      caches.open(CACHE).then((c) => c.put(req, copy));
      return res;
    }).catch(() => caches.match(req).then((hit) => hit || caches.match("index.html"))));
  } else {
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
  }
});
