// TradeJournal's own phone notifications (backend/app/engine/web_push.py). The server sends one encrypted JSON
// payload per ping: { title, body, url, loud, kind, tag }. Every push shows a notification (iPhone drops a
// subscription that receives pushes it does not show). A tap opens the ping's url in the app: the desk card.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data ? event.data.text() : "" }; }
  const title = data.title || "TradeJournal";
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || "",
    icon: "/icon-192.png",
    badge: "/icon-192.png",
    tag: data.tag || undefined,
    silent: !data.loud,
    requireInteraction: !!data.loud,
    data: { url: data.url || "/copilot-lab" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || "/copilot-lab", self.location.origin);
  if (url.origin !== self.location.origin) return; // only this app's own pages
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of open) {
      if (new URL(client.url).origin === url.origin && "navigate" in client) {
        await client.focus();
        try { await client.navigate(url.href); } catch { /* uncontrolled page: focus is enough, open a fresh one */ return self.clients.openWindow(url.href); }
        return;
      }
    }
    return self.clients.openWindow(url.href);
  })());
});
