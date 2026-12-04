const CACHE_NAME = 'ag-companion-shell-v260';
const STATIC_ASSETS = [
  '/app.css',
  '/fonts/antigravity-fonts.css',
  '/manifest.webmanifest',
  '/icons/menu_9_admin_shield.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(STATIC_ASSETS).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/ws')) return;

  // Static immutable assets: cache-first with background refresh
  if (url.pathname.startsWith('/fonts/') || url.pathname.startsWith('/icons/') || url.pathname === '/app.css') {
    event.respondWith(
      caches.match(req).then((cached) => {
        const net = fetch(req).then((resp) => {
          if (resp && resp.ok) {
            const clone = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, clone)).catch(() => {});
          }
          return resp;
        }).catch(() => cached);
        return cached || net;
      })
    );
    return;
  }

  // HTML shell: network-first so updates land immediately
  if (url.pathname === '/' || url.pathname === '/index.html') {
    event.respondWith(
      fetch(req).catch(() => caches.match(req))
    );
  }
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const cid = (event.notification.data && event.notification.data.conversationId) || '';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ('focus' in client) {
          client.focus();
          if (cid) {
            client.postMessage({ type: 'open_conversation', conversationId: cid });
          }
          return;
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow('/');
      }
    })
  );
});
