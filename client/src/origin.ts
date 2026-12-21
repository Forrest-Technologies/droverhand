// A device session belongs to one HTTPS origin. Loopback HTTP exists so a local server and the tests can sign in.
const loopback = new Set(['localhost', '127.0.0.1', '::1', '[::1]'])

export function parseOrigin(input: string): string {
    const trimmed = input.trim().replace(/\/+$/, '')
    if (!trimmed) throw new Error('Enter the server’s address.')
    const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`
    let url: URL
    try {
        url = new URL(withScheme)
    } catch {
        throw new Error('Enter the server’s address.')
    }
    if (url.username || url.password) throw new Error('The server address cannot include a username or password.')
    if (url.pathname !== '/' || url.search || url.hash) throw new Error('The server address is only the origin.')
    const secure = url.protocol === 'https:' || (url.protocol === 'http:' && loopback.has(url.hostname))
    if (!secure) throw new Error('The server address must be an HTTPS origin.')
    return url.origin
}

/** Resolves an API path against the signed-in origin and refuses anything that leaves `/api/`. */
export function apiUrl(origin: string, path: string): string {
    if (!path.startsWith('/api/')) {
        throw new Error('The request did not name an API on the selected DroverHand server.')
    }
    const url = new URL(path, origin)
    if (url.origin !== origin || !url.pathname.startsWith('/api/')) {
        throw new Error('The request did not name an API on the selected DroverHand server.')
    }
    return url.href
}
