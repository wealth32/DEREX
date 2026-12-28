self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (error) {
    payload = { title: "Friend Hub", body: "You have a new message" };
  }

  const options = {
    body: payload.body || "You have a new message",
    icon: payload.icon || "/static/images/friend-hub-logo.jpg",
    badge: "/static/images/friend-hub-logo.jpg",
    tag: `friendhub-message-${payload.id || "new"}`,
    renotify: false,
    data: { url: payload.url || "/messages" },
  };
  event.waitUntil(
    self.registration.showNotification(payload.title || "Friend Hub", options),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    const target = new URL(event.notification.data?.url || "/messages", self.location.origin);
    if (target.origin !== self.location.origin) return;
    const windows = await self.clients.matchAll({
      type: "window",
      includeUncontrolled: true,
    });
    for (const client of windows) {
      if (client.url.startsWith(self.location.origin) && "focus" in client) {
        await client.navigate(target.href);
        await client.focus();
        return;
      }
    }
    await self.clients.openWindow(target.href);
  })());
});
