/** Loopback HTTP is allowed so a local server and the tests can be reached. */
const loopbackHosts = new Set(['localhost', '127.0.0.1', '::1', '[::1]'])

export type ServerAddress = {
    origin: string
    host: string
    loopback: boolean
    schemeOmitted: boolean
    typedHttp: boolean
}

const emptyAddress = 'Enter the address of your DroverHand server.'
const notAnAddress = 'That is not a server address. It looks like drover.example.org.'

/** Reads what a person typed and returns the canonical origin to try. */
export function readServerAddress(input: string): ServerAddress {
    const trimmed = input.trim()
    if (!trimmed) throw new Error(emptyAddress)
    const typedHttp = /^http:\/\//i.test(trimmed)
    const schemeOmitted = !/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed)
    const withScheme = schemeOmitted ? `https://${trimmed}` : trimmed
    let url: URL
    try {
        url = new URL(withScheme)
    } catch {
        throw new Error(notAnAddress)
    }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') throw new Error(notAnAddress)
    if (!url.hostname) throw new Error(notAnAddress)
    const loopback = loopbackHosts.has(url.hostname)
    if (url.protocol === 'http:' && !loopback) {
        url = new URL(`https://${url.host}`)
    }
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) {
        throw new Error(notAnAddress)
    }
    return {
        origin: url.origin,
        host: url.host,
        loopback,
        schemeOmitted,
        typedHttp: typedHttp && !loopback,
    }
}

export function loopbackHttpOrigin(origin: string): string | null {
    let url: URL
    try {
        url = new URL(origin)
    } catch {
        return null
    }
    if (url.protocol !== 'https:' || !loopbackHosts.has(url.hostname)) return null
    return `http://${url.host}`
}
