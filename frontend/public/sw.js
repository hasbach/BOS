/* BOS service worker (T082): keeps the static shell files (built scripts, styles, fonts, icons) so the
 * app opens quickly, and does nothing else. It never touches /api/ (every API request goes straight
 * to the network, so nothing from the server is ever kept or shown stale), never takes over page
 * navigations, and never handles anything but same-origin GET requests. Offline, the page already
 * on screen shows the offline notice (OfflineNotice); nothing is queued to send later. */

const CACHE = "bos-shell-v1";
const MAX_STATIC_ENTRIES = 120;
const STATIC_ASSET = /^\/_next\/static\//;
const ICON_ASSET = /^\/icons\//;

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) => Promise.all(names.filter((name) => name !== CACHE).map((name) => caches.delete(name))))
      .then(() => self.clients.claim()),
  );
});

function isCacheableResponse(response) {
  return Boolean(response && response.ok && response.type === "basic");
}

async function trimStaticCache(cache) {
  if (typeof cache.keys !== "function" || typeof cache.delete !== "function") return;
  const keys = await cache.keys();
  const staticKeys = keys.filter((key) => {
    try {
      return STATIC_ASSET.test(new URL(key.url).pathname);
    } catch {
      return false;
    }
  });
  const excess = staticKeys.length - MAX_STATIC_ENTRIES;
  if (excess <= 0) return;
  await Promise.all(staticKeys.slice(0, excess).map((key) => cache.delete(key)));
}

function storeInCache(cache, request, response, trim) {
  if (!isCacheableResponse(response)) return Promise.resolve();
  const write = cache.put(request, response.clone());
  return (trim ? write.then(() => trimStaticCache(cache)) : write).catch(() => {});
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // The API is never cached, whatever else the rules below might match.
  if (url.pathname.startsWith("/api/")) return;

  if (STATIC_ASSET.test(url.pathname)) {
    event.respondWith(
      caches.open(CACHE).then((cache) =>
        cache.match(request).then(
          (hit) =>
            hit ||
            fetch(request).then((response) => {
              event.waitUntil(storeInCache(cache, request, response, true));
              return response;
            }),
        ),
      ),
    );
    return;
  }

  if (ICON_ASSET.test(url.pathname)) {
    event.respondWith(
      caches.open(CACHE).then((cache) =>
        cache.match(request).then((hit) => {
          const network = fetch(request)
            .then((response) => {
              event.waitUntil(storeInCache(cache, request, response, false));
              return response;
            })
            .catch(() => hit);
          if (hit) {
            event.waitUntil(network);
            return hit;
          }
          return network;
        }),
      ),
    );
  }
});
