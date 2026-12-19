const KF_CACHE_NAME = 'kfarmer-shell-v7';
const KF_SHELL_ASSETS = [
  '/',
  '/market-hub',
  '/static/css/base.css',
  '/static/manifest.json',
  '/static/icons/kfarmer-icon.svg',
  '/static/js/mobile-keyboard.js',
  '/static/js/pwa.js'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(KF_CACHE_NAME).then((cache) => cache.addAll(KF_SHELL_ASSETS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== KF_CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/socket.io/')) return;

  const shouldRevalidate =
    req.mode === 'navigate' ||
    url.pathname.startsWith('/static/js/') ||
    url.pathname.startsWith('/static/css/');

  // Network-first with cache fallback for offline resilience
  event.respondWith(
    fetch(shouldRevalidate ? new Request(req, { cache: 'no-cache' }) : req)
      .then((res) => {
        if (res && res.status === 200 && (url.pathname.startsWith('/static/') || req.mode === 'navigate')) {
          const clone = res.clone();
          caches.open(KF_CACHE_NAME).then((cache) => cache.put(req, clone)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req).then((cached) => cached || caches.match('/')))
  );
});

self.addEventListener('push', (event) => {
  let payload = {
    title: 'KFarmer Alert',
    body: 'You have a new marketplace update.',
    url: '/orders'
  };
  try {
    if (event.data) {
      const parsed = event.data.json();
      payload = Object.assign(payload, parsed || {});
    }
  } catch (e) {
    try {
      if (event.data) payload.body = event.data.text();
    } catch (e2) {}
  }

  event.waitUntil(
    self.registration.showNotification(payload.title || 'KFarmer Alert', {
      body: payload.body || 'Marketplace notification',
      icon: '/static/icons/kfarmer-icon.svg',
      badge: '/static/icons/kfarmer-icon.svg',
      data: { url: payload.url || '/' }
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientsArr) => {
      for (const client of clientsArr) {
        if (client.url.includes(targetUrl) && 'focus' in client) {
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
