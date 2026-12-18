import { cookieJar, type CookieJar } from './cookies.ts'
import { ApiError, openHttp, sendHttp, type FetchLike, type HttpResult } from './http.ts'
import { parseOrigin } from './origin.ts'

export type SecretStore = {
    get(key: string): Promise<string | null>
    set(key: string, value: string): Promise<void>
    remove(key: string): Promise<void>
}

export type WireSpace = { id: string; kind: string; name: string; slug: string; role: string }

export type WireSession = {
    userId: string
    email: string
    displayName: string
    spaces: WireSpace[]
    sessionOnly: boolean
}

export type ClientOptions = {
    mode: 'browser' | 'device'
    fetch?: FetchLike
    store?: SecretStore
    readAntiforgery?: (origin: string) => string | null
    now?: () => number
    timeoutMs?: number
}

type Access = { origin: string; token: string; expiresAt: number }

const refreshSkewMs = 30_000
const antiforgeryCookie = 'XSRF-TOKEN'

/** Same key NativeSession writes: the origin's absolute URI, with its trailing slash. */
export function refreshKey(origin: string): string {
    return `drover.native.refresh:${origin}/`
}

export function memoryStore(): SecretStore {
    const values = new Map<string, string>()
    return {
        get: async (key) => values.get(key) ?? null,
        set: async (key, value) => {
            values.set(key, value)
        },
        remove: async (key) => {
            values.delete(key)
        },
    }
}

export function createSession(options: ClientOptions) {
    if (options.mode !== 'browser' && options.mode !== 'device') throw new Error('Choose a browser or device session.')
    if (options.mode === 'device' && !options.store) throw new Error('A device session needs a secret store.')
    const fetchImpl = (options.fetch ?? globalThis.fetch) as FetchLike
    const now = options.now ?? Date.now
    const timeoutMs = options.timeoutMs ?? 100_000
    const jar: CookieJar = cookieJar()
    const memory = new Map<string, string>()
    const resets = new Set<() => void>()
    let origin: string | null = null
    let access: Access | null = null
    let person: WireSession | null = null
    let spaceId: string | null = null
    let generation = 0
    const volatile = new Set<string>()
    let refreshing: { origin: string; promise: Promise<string | null> } | null = null

    function notify() {
        generation += 1
        for (const reset of resets) reset()
    }

    function dropScope() {
        spaceId = null
        notify()
    }

    function changed(current: string) {
        if (origin !== current) throw new Error('The server changed before the request was sent.')
    }

    async function readRefresh(current: string): Promise<string | null> {
        const remembered = memory.get(current)
        if (remembered) return remembered
        if (!options.store) return null
        try {
            return await options.store.get(refreshKey(current))
        } catch {
            throw new Error('The device could not read the saved DroverHand session.')
        }
    }

    async function saveRefresh(current: string, token: string) {
        memory.set(current, token)
        if (!options.store) return
        try {
            await options.store.set(refreshKey(current), token)
            volatile.delete(current)
        } catch {
            volatile.add(current)
        }
    }

    async function forget(current: string) {
        memory.delete(current)
        volatile.delete(current)
        if (access?.origin === current) access = null
        if (!options.store) return
        try {
            await options.store.remove(refreshKey(current))
        } catch {
            // The sign-out still stands. The next restore reports a keychain that cannot be read.
        }
    }

    function tokenOf(current: string): string | null {
        return options.readAntiforgery?.(current) ?? jar.get(current, antiforgeryCookie)
    }

    async function raw(
        method: string,
        current: string,
        path: string,
        body: unknown,
        anonymous: boolean,
        bare = false,
    ): Promise<HttpResult> {
        const bearer = anonymous ? null : await authorization(current)
        changed(current)
        const antiforgery = bare ? null : await ensureAntiforgery(current, bearer, method)
        const result = await sendHttp({
            origin: current,
            path,
            method,
            body,
            bearer,
            cookie: !bare && options.mode === 'device' && !bearer ? jar.header(current) : null,
            antiforgery,
            credentials: options.mode === 'browser' ? 'include' : 'omit',
            fetch: fetchImpl,
            timeoutMs,
        })
        for (const cookie of result.cookies) jar.store(current, cookie)
        return result
    }

    async function issue(current: string) {
        const result = await raw('GET', current, '/api/antiforgery', undefined, true)
        if (!tokenOf(current) && result.cookies.length === 0 && !options.readAntiforgery?.(current)) {
            throw new Error('DroverHand did not issue a request token.')
        }
    }

    async function ensureAntiforgery(current: string, bearer: string | null, method: string): Promise<string | null> {
        if (bearer || method === 'GET' || method === 'HEAD') return null
        if (!tokenOf(current)) await issue(current)
        const token = tokenOf(current)
        if (!token) throw new Error('DroverHand did not issue a request token.')
        return token
    }

    async function authorization(current: string, rejected?: string): Promise<string | null> {
        if (options.mode !== 'device') return null
        if (access && access.origin === current && access.token !== rejected && access.expiresAt - now() > refreshSkewMs) {
            return access.token
        }
        if (refreshing?.origin !== current) {
            const promise = refresh(current).finally(() => {
                if (refreshing?.promise === promise) refreshing = null
            })
            refreshing = { origin: current, promise }
        }
        return refreshing.promise
    }

    async function refresh(current: string): Promise<string | null> {
        if (access?.origin === current) access = null
        const refreshToken = await readRefresh(current)
        if (!refreshToken) return null
        try {
            const result = await raw('POST', current, '/api/native/refresh', { refreshToken }, true, true)
            const issued = readTokens(result.value)
            await saveRefresh(current, issued.refreshToken)
            const next = { origin: current, token: issued.accessToken, expiresAt: now() + issued.expiresIn * 1000 }
            if (origin === current) access = next
            return next.token
        } catch (error) {
            if (error instanceof ApiError && error.status === 401) {
                await forget(current)
                return null
            }
            throw error
        }
    }

    async function exchange(current: string): Promise<boolean> {
        await forget(current)
        try {
            const result = await raw('POST', current, '/api/native/session', undefined, true)
            const issued = readTokens(result.value)
            await saveRefresh(current, issued.refreshToken)
            access = { origin: current, token: issued.accessToken, expiresAt: now() + issued.expiresIn * 1000 }
            return true
        } catch {
            return false
        }
    }

    return {
        get origin() {
            return origin
        },
        get person() {
            return person
        },
        get spaceId() {
            return spaceId
        },
        get generation() {
            return generation
        },
        onReset(listener: () => void) {
            resets.add(listener)
            return () => {
                resets.delete(listener)
            }
        },
        bind(next: string) {
            const parsed = parseOrigin(next)
            if (parsed === origin) return
            origin = parsed
            access = null
            person = null
            dropScope()
        },
        useSpace(account: string, space: string) {
            if (!person || !origin) throw new Error('Sign in before continuing.')
            if (account !== person.email && account !== person.userId) {
                throw new Error('This request belongs to another account.')
            }
            if (!person.spaces.some((item) => item.id === space)) {
                throw new Error('This request belongs to another space.')
            }
            if (spaceId === space) return
            spaceId = space
            notify()
        },
        async signIn(email: string, password: string): Promise<WireSession> {
            if (!origin) throw new Error('Choose a server first.')
            if (!email.trim() || !password) throw new Error('Enter an email and a password.')
            const current = origin
            await issue(current)
            changed(current)
            const result = await raw('POST', current, '/api/sign-in', { email, password }, true)
            changed(current)
            const signed = readSession(result.value)
            let sessionOnly = false
            if (options.mode === 'device') {
                const exchanged = await exchange(current)
                changed(current)
                sessionOnly = !exchanged || volatile.has(current)
                if (exchanged) jar.clear(current)
            }
            person = { ...signed, sessionOnly }
            dropScope()
            return person
        },
        async restore(): Promise<WireSession | null> {
            if (!origin) throw new Error('Choose a server first.')
            const current = origin
            try {
                const result = await raw('GET', current, '/api/session', undefined, false)
                changed(current)
                person = { ...readSession(result.value), sessionOnly: options.mode === 'device' && volatile.has(current) }
                return person
            } catch (error) {
                if (!(error instanceof ApiError) || error.status !== 401) throw error
                if (options.mode === 'device') {
                    const renewed = await authorization(current, access?.token)
                    if (renewed && origin === current) {
                        try {
                            const result = await raw('GET', current, '/api/session', undefined, false)
                            changed(current)
                            person = { ...readSession(result.value), sessionOnly: volatile.has(current) }
                            return person
                        } catch (retry) {
                            if (!(retry instanceof ApiError) || retry.status !== 401) throw retry
                        }
                    }
                }
                person = null
                access = null
                return null
            }
        },
        async signOut() {
            if (!origin) {
                person = null
                access = null
                dropScope()
                return
            }
            const current = origin
            try {
                await raw('POST', current, '/api/sign-out', undefined, false)
            } catch (error) {
                if (!(error instanceof ApiError && error.status === 401)) throw error
            }
            access = null
            if (origin === current) person = null
            jar.clear(current)
            await forget(current)
            if (origin === current) dropScope()
        },
        async openStream(path: string, lastSeq: number | null, signal: AbortSignal) {
            const current = origin
            if (!current) throw new Error('Choose a server first.')
            const bearer = await authorization(current)
            changed(current)
            const headers: Record<string, string> = {}
            if (typeof lastSeq === 'number') headers['Last-Event-ID'] = String(lastSeq)
            return openHttp({
                origin: current,
                path,
                method: 'GET',
                bearer,
                cookie: options.mode === 'device' && !bearer ? jar.header(current) : null,
                credentials: options.mode === 'browser' ? 'include' : 'omit',
                accept: 'text/event-stream',
                headers,
                fetch: fetchImpl,
                timeoutMs,
                signal,
                stream: true,
            })
        },
        request(method: string, path: string, body?: unknown) {
            const current = origin
            if (!current) return Promise.reject(new Error('Choose a server first.'))
            return raw(method, current, path, body, false)
        },
    }
}

function readSession(value: unknown): Omit<WireSession, 'sessionOnly'> {
    const record = objectOf(value)
    if (!Array.isArray(record.spaces)) throw new Error('The server’s session could not be read.')
    return {
        userId: text(record, 'userId'),
        email: text(record, 'email'),
        displayName: text(record, 'displayName'),
        spaces: record.spaces.map((item) => {
            const space = objectOf(item)
            return {
                id: text(space, 'id'),
                kind: text(space, 'kind'),
                name: text(space, 'name'),
                slug: text(space, 'slug'),
                role: text(space, 'role'),
            }
        }),
    }
}

function readTokens(value: unknown): { accessToken: string; refreshToken: string; expiresIn: number } {
    const record = objectOf(value)
    const accessToken = record.accessToken
    const refreshToken = record.refreshToken
    const expiresIn = record.expiresIn
    const usable =
        typeof accessToken === 'string' &&
        accessToken.length > 0 &&
        typeof refreshToken === 'string' &&
        refreshToken.length > 0 &&
        typeof expiresIn === 'number' &&
        Number.isInteger(expiresIn) &&
        expiresIn > 0 &&
        expiresIn <= 3600
    if (!usable) throw new Error('DroverHand did not issue a usable native session.')
    return { accessToken, refreshToken, expiresIn }
}

function objectOf(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The server’s session could not be read.')
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new Error('The server’s session could not be read.')
    return value
}
