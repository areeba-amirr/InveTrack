/* InvTrack service-worker extension (Phase 7), loaded by the generated Workbox worker.
 *
 * Background Sync (where the browser supports it) only WAKES an open InvTrack tab: the tab
 * performs the synchronization, because the access token exists only in page memory and is
 * never given to the service worker or stored. Browsers without Background Sync rely on the
 * page's own triggers (reconnect, resume, timer, "Sync now"). */
self.addEventListener('sync', (event) => {
  if (event.tag !== 'invtrack-sync') return
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      for (const client of clients) client.postMessage({ type: 'invtrack-sync' })
    }),
  )
})
