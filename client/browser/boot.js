// Registers the installable app's worker at the root. A new worker waits until the page
// asks it to take over. This file never reloads and never sends SKIP_WAITING.
;(() => {
    if (!('serviceWorker' in navigator)) return
    navigator.serviceWorker
        .register('/service-worker.js', { scope: '/', updateViaCache: 'none' })
        .catch(() => {})
})()
