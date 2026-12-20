// Browser-like cookie and fetch host for the disposable integration smoke.
// Keeps HttpOnly cookies out of readCookie() and hides Set-Cookie from response headers,
// matching what createBrowserEntryTransport sees inside a browser page.
import { createHash } from 'node:crypto'

export function createBrowserSession(origin, fetchImpl = globalThis.fetch) {
    const jar = new Map()
    const calls = []

    function storeCookie(setCookie) {
        const parts = setCookie.split(';').map((part) => part.trim())
        const pair = parts[0]
        if (!pair) return
        const eq = pair.indexOf('=')
        if (eq <= 0) return
        const name = pair.slice(0, eq).trim()
        const value = pair.slice(eq + 1).trim()
        const attrs = parts.slice(1)
        const httpOnly = attrs.some((attr) => attr.toLowerCase() === 'httponly')
        if (expired(attrs, value)) {
            jar.delete(name)
            return
        }
        jar.set(name, { value, httpOnly })
    }

    function cookieHeader() {
        if (jar.size === 0) return null
        return [...jar].map(([name, entry]) => `${name}=${entry.value}`).join('; ')
    }

    function readCookie() {
        const visible = [...jar]
            .filter(([, entry]) => !entry.httpOnly)
            .map(([name, entry]) => `${name}=${entry.value}`)
        return visible.length > 0 ? visible.join('; ') : null
    }

    async function browserFetch(url, init = {}) {
        const parsed = new URL(url)
        if (parsed.origin !== origin) {
            throw new Error(`Browser session refused foreign origin ${parsed.origin}.`)
        }
        const headers = new Headers(init.headers)
        const scriptCookie = headers.get('cookie')
        const scriptAuthorization = headers.get('authorization')
        const xsrf = headers.get('x-xsrf-token')
        const credentials = init.credentials ?? 'same-origin'
        const sentCookies = credentials === 'include' ? [...jar.keys()] : []
        calls.push({
            method: init.method ?? 'GET',
            path: parsed.pathname,
            credentials,
            scriptCookie,
            scriptAuthorization,
            xsrfHash: xsrf ? hash(xsrf) : null,
            hasXsrf: Boolean(xsrf),
            sentCookies,
        })
        if (credentials === 'include') {
            const cookie = cookieHeader()
            if (cookie) headers.set('cookie', cookie)
        }
        const response = await fetchImpl(url, { ...init, headers })
        const setCookies =
            typeof response.headers.getSetCookie === 'function'
                ? response.headers.getSetCookie()
                : response.headers.get('set-cookie')
                  ? [response.headers.get('set-cookie')]
                  : []
        for (const cookie of setCookies) storeCookie(cookie)
        return {
            ok: response.ok,
            status: response.status,
            type: response.type,
            headers: {
                get(name) {
                    return String(name).toLowerCase() === 'set-cookie' ? null : response.headers.get(name)
                },
                getSetCookie() {
                    return []
                },
            },
            text: () => response.text(),
            body: response.body,
        }
    }

    return {
        fetch: browserFetch,
        readCookie,
        cookieHeader,
        calls,
        hasCookie: (name) => jar.has(name),
        isHttpOnly: (name) => jar.get(name)?.httpOnly === true,
        xsrf: () => jar.get('XSRF-TOKEN')?.value ?? null,
        xsrfHash: () => {
            const value = jar.get('XSRF-TOKEN')?.value
            return value ? hash(value) : null
        },
    }
}

function expired(attrs, value) {
    if (!value) return true
    for (const attr of attrs) {
        const lower = attr.toLowerCase()
        if (lower.startsWith('max-age=')) {
            const seconds = Number(attr.slice('max-age='.length).trim())
            if (!Number.isNaN(seconds) && seconds <= 0) return true
        } else if (lower.startsWith('expires=')) {
            const at = Date.parse(attr.slice('expires='.length).trim())
            if (!Number.isNaN(at) && at <= Date.now()) return true
        }
    }
    return false
}

function hash(value) {
    return createHash('sha256').update(value).digest('hex')
}
