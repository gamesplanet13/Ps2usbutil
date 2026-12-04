const CACHE = 'gamesplanet-ps2-usb-v2';
const shell = ['/', '/app.js', '/opl.js', '/sha.js', '/style.css', '/icon.svg', '/manifest.webmanifest'];
self.addEventListener('install', event => event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(shell))));
self.addEventListener('activate', event => event.waitUntil(caches.keys().then(keys =>
  Promise.all(keys.filter(key => key !== CACHE && key.startsWith('gamesplanet-ps2-usb-')).map(key => caches.delete(key))))));
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method === 'GET' && url.origin === self.location.origin && shell.includes(url.pathname))
    event.respondWith(fetch(event.request).catch(() => caches.match(url.pathname)));
});
