const CACHE = "sol-desk-pages-v1";
const SHELL = ["./", "styles.css", "app.js", "engine.js", "manifest.webmanifest", "icon-192.png", "icon-512.png"];
self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).catch(() => {}));
  self.skipWaiting();
});
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.includes("/data/")) return;
  event.respondWith(fetch(event.request).catch(() => caches.match(event.request)));
});
