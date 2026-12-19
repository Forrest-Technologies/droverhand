import { pageOriginOf } from './sessionScope.ts'

const cookieName = 'XSRF-TOKEN'

export type BrowserCookieHost = {
    pageOrigin?: string
    readCookie?: () => string | null
}

/** Reads the readable XSRF-TOKEN cookie for this page origin only. */
export function readBrowserAntiforgery(host: BrowserCookieHost = {}): (origin: string) => string | null {
    const pageOrigin = pageOriginOf(host.pageOrigin)
    return (origin) => {
        if (!pageOrigin || origin !== pageOrigin) return null
        const cookie = host.readCookie ? host.readCookie() : documentCookie()
        return cookieValue(cookie, cookieName)
    }
}

function documentCookie(): string | null {
    const document = (globalThis as { document?: { cookie?: string } }).document
    return typeof document?.cookie === 'string' ? document.cookie : null
}

function cookieValue(cookie: string | null, name: string): string | null {
    if (!cookie) return null
    for (const part of cookie.split(';')) {
        const trimmed = part.trim()
        const eq = trimmed.indexOf('=')
        if (eq <= 0) continue
        if (trimmed.slice(0, eq) !== name) continue
        const raw = trimmed.slice(eq + 1)
        try {
            return decodeURIComponent(raw)
        } catch {
            return raw
        }
    }
    return null
}
