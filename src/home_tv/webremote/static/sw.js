// Service worker веб-пульта: кэширует оболочку (страница, стили, скрипт, иконки) для
// быстрого запуска с экрана «Домой». API и WebSocket не кэшируются.
const CACHE = "home-tv-remote-v12";
const SHELL = ["/", "/style.css", "/app.js", "/manifest.webmanifest", "/icon-180.png", "/icon-192.png"];
self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || !SHELL.includes(url.pathname)) return;
  // сначала сеть (свежая версия), при недоступности — кэш
  e.respondWith(fetch(e.request).then((r) => {
    const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); return r;
  }).catch(() => caches.match(e.request)));
});
