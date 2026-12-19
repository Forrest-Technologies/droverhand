export type CookieJar = {
    store(origin: string, setCookie: string): void
    header(origin: string): string | null
    get(origin: string, name: string): string | null
    clear(origin: string): void
}

/** Cookies stay on the origin that set them. A second server never receives the first server's jar. */
export function cookieJar(): CookieJar {
    const jars = new Map<string, Map<string, string>>()
    return {
        store(origin, setCookie) {
            const [pair] = setCookie.split(';')
            if (!pair) return
            const eq = pair.indexOf('=')
            if (eq <= 0) return
            const name = pair.slice(0, eq).trim()
            const value = pair.slice(eq + 1).trim()
            const jar = jars.get(origin) ?? new Map<string, string>()
            if (expired(setCookie, value)) jar.delete(name)
            else jar.set(name, value)
            jars.set(origin, jar)
        },
        header(origin) {
            const jar = jars.get(origin)
            if (!jar || jar.size === 0) return null
            return [...jar].map(([name, value]) => `${name}=${value}`).join('; ')
        },
        get(origin, name) {
            return jars.get(origin)?.get(name) ?? null
        },
        clear(origin) {
            jars.delete(origin)
        },
    }
}

function expired(setCookie: string, value: string): boolean {
    if (!value) return true
    const maxAge = setCookie.match(/(?:^|;)\s*max-age=(-?\d+)/i)
    if (maxAge && Number(maxAge[1]) <= 0) return true
    const expires = setCookie.match(/(?:^|;)\s*expires=([^;]+)/i)
    if (!expires) return false
    const at = Date.parse(expires[1].trim())
    return !Number.isNaN(at) && at <= Date.now()
}
