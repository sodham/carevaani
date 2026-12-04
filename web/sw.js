// Minimal service worker so the attendant app installs as a PWA. Network-first; no offline data caching of patient info.
self.addEventListener('install', (e) => self.skipWaiting());
self.addEventListener('activate', (e) => self.clients.claim());
self.addEventListener('fetch', () => {});
