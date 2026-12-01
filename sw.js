const CACHE_NAME = 'kpss-radar-v1';
const ASSETS = [
  './',
  './index.html',
  './manifest.json',
  './icon.svg',
  './icon-192.png',
  './icon-512.png',
  './data.json'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  if (event.request.url.includes('data.json')) {
    event.respondWith(
      fetch(event.request).catch(() => caches.match(event.request))
    );
    return;
  }
  event.respondWith(
    caches.match(event.request).then((cached) => cached || fetch(event.request))
  );
});

// Bildirime tıklandığında ilgili resmi kurum sayfasını aç
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || './index.html';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if (client.url === targetUrl && 'focus' in client) {
          return client.focus();
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(targetUrl);
      }
    })
  );
});

// Periyodik arka plan taraması (destekleyen Android/Chrome cihazlarda)
self.addEventListener('periodicsync', (event) => {
  if (event.tag === 'kpss-daily-sync') {
    event.waitUntil(checkUpdatesInBackground());
  }
});

async function checkUpdatesInBackground() {
  try {
    const res = await fetch('./data.json?t=' + Date.now());
    const data = await res.json();
    const items = (data.items || []).filter((i) => i.is_new);
    for (const item of items.slice(0, 3)) {
      await self.registration.showNotification(`[${item.source}] Yeni Resmî İlan`, {
        body: item.title,
        icon: './icon.svg',
        badge: './icon.svg',
        tag: item.id,
        data: { url: item.url }
      });
    }
  } catch (e) {
    // Sessiz hata yönetimi
  }
}
