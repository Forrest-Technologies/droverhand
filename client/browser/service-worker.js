// App shell worker for the installable browser client. It stores only the static files
// listed below. API answers, health checks, previews, and every other origin stay on the
// network. A new worker waits; it takes over only after SKIP_WAITING.
const VERSION = '__DROVER_SHELL_VERSION__'
const CACHE = `drover-shell-${VERSION}`
const SHELL = [
    '/',
    '/index.html',
    '/app.js',
    '/boot.js',
    '/manifest.webmanifest',
    '/favicon.ico',
    '/favicon.svg',
    '/favicon-16.png',
    '/favicon-32.png',
    '/favicon-48.png',
    '/apple-touch-icon.png',
    '/icon-192.png',
    '/icon-512.png',
    '/maskable-192.png',
    '/maskable-512.png',
    '/THIRD-PARTY-NOTICES.txt',
]
const SERVER = ['/api/', '/health/', '/preview/', '/auth/', '/hubs/', '/native/', '/openapi/', '/oauth/']

self.addEventListener('install', (event) => {
    event.waitUntil(cacheShell())
})

self.addEventListener('activate', (event) => {
    event.waitUntil(dropOldShells().then(() => self.clients.claim()))
})

self.addEventListener('message', (event) => {
    if (event.origin !== self.location.origin) return
    if (event.data && event.data.type === 'SKIP_WAITING') {
        event.waitUntil(self.skipWaiting())
    }
})

self.addEventListener('fetch', (event) => {
    if (answersFor(event.request)) event.respondWith(answer(event.request))
})

function absolute(path) {
    return new URL(path, self.location.origin).href
}

async function cacheShell() {
    const cache = await caches.open(CACHE)
    await cache.addAll(SHELL.map((url) => new Request(absolute(url), { cache: 'reload' })))
}

async function dropOldShells() {
    const names = await caches.keys()
    await Promise.all(
        names
            .filter((name) => name.startsWith('drover-shell-') && name !== CACHE)
            .map((name) => caches.delete(name)),
    )
}

function answersFor(request) {
    const url = new URL(request.url)
    return (
        request.method === 'GET' &&
        url.origin === self.location.origin &&
        !SERVER.some((prefix) => url.pathname === prefix.slice(0, -1) || url.pathname.startsWith(prefix))
    )
}

async function answer(request) {
    try {
        const cache = await caches.open(CACHE)
        return isPage(request) ? await page(request, cache) : await asset(request, cache)
    } catch {
        return Response.error()
    }
}

function isPage(request) {
    const wantsHtml = request.headers.get('accept')?.includes('text/html') === true
    const last = new URL(request.url).pathname.split('/').pop() ?? ''
    return request.mode === 'navigate' || (wantsHtml && !last.includes('.'))
}

async function page(request, cache) {
    try {
        return await fetch(request)
    } catch {
        return (await cache.match(absolute('/index.html'))) ?? (await cache.match(absolute('/'))) ?? Response.error()
    }
}

async function asset(request, cache) {
    const path = new URL(request.url).pathname
    if (!SHELL.includes(path)) return fetch(request)
    try {
        const fresh = await fetch(request)
        if (fresh.ok) await cache.put(absolute(path), fresh.clone())
        return fresh
    } catch {
        return (await cache.match(absolute(path))) ?? Response.error()
    }
}

// Push handlers, when present, are appended at build time from client/browser/pushWorker.js.
