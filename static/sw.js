/* HomeCloud 最小 Service Worker：让网页可安装到桌面，请求直接走网络 */
self.addEventListener('install', (event) => { self.skipWaiting(); });
self.addEventListener('activate', (event) => { event.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', () => { /* 默认走网络，不做缓存 */ });
