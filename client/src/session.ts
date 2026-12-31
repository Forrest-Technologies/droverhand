import { registrationStatus, type PasswordChange, type PasswordReset, type Registration } from './accountAccess.ts'
import type { SetupStatus } from './client.ts'
import { cookieJar, type CookieJar } from './cookies.ts'
import { ApiError, openHttp, sendHttp, type FetchLike, type HttpResult } from './http.ts'
import { parseOrigin } from './origin.ts'
import { checkServerAddress, preflightTimeoutMs } from './serverCheck.ts'
import {
    assertHold,
    captureHold,
    originKey,
    pageOriginOf,
    parseStoredOrigin,
    type SessionScope,
} from './sessionScope.ts'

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
    /** Browser page origin. When omitted, `location.origin` is used when it exists. */
    pageOrigin?: string
}

export type SessionAuthorization = {
    bearer: string | null
    cookie: string | null
    antiforgery: string | null
    credentials: 'include' | 'omit'
}

type Access = { origin: string; token: string; expiresAt: number }

const refreshSkewMs = 30_000
const antiforgeryCookie = 'XSRF-TOKEN'
const browserLocked = 'The browser stays on this server.'

/** Same key NativeSession writes: the origin's absolute URI, with its trailing slash. */
export function refreshKey(origin: string): string {
    return `drover.native.refresh:${origin}/`
}

export { originKey }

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
    const lockedOrigin = options.mode === 'browser' ? pageOriginOf(options.pageOrigin) : null
    let origin: string | null = lockedOrigin
    let access: Access | null = null
    let person: WireSession | null = null
    let spaceId: string | null = null
    let generation = 0
    let addressLoad = 0
    let authEpoch = 0
    const volatile = new Set<string>()
    const persist = new Map<string, number>()
    const writes = new Map<string, Promise<void>>()
    let refreshing: { origin: string; promise: Promise<string | null> } | null = null

    function notify() {
        generation += 1
        for (const reset of resets) reset()
    }

    function dropScope() {
        spaceId = null
        notify()
    }

    function snapshot() {
        return { origin, person, spaceId, generation }
    }

    function changed(current: string) {
        if (origin !== current) throw new Error('The server changed before the request was sent.')
    }

    function holdNow() {
        const hold = captureHold(snapshot())
        if (!hold) throw new Error('Choose a server first.')
        return hold
    }

    function checkHold(hold: ReturnType<typeof holdNow>) {
        assertHold(snapshot(), hold)
    }

    async function readStore(key: string, failed: string): Promise<string | null> {
        if (!options.store) return null
        try {
            return await options.store.get(key)
        } catch {
            throw new Error(failed)
        }
    }

    async function writeStore(key: string, value: string): Promise<boolean> {
        if (!options.store) return false
        try {
            await options.store.set(key, value)
            return true
        } catch {
            return false
        }
    }

    async function removeStore(key: string) {
        if (!options.store) return
        try {
            await options.store.remove(key)
        } catch {
            // The sign-out still stands. The next restore reports a keychain that cannot be read.
        }
    }

    function persistOf(current: string) {
        return persist.get(current) ?? 0
    }

    function enqueue(current: string, work: () => Promise<void>) {
        const previous = writes.get(current) ?? Promise.resolve()
        const next = previous.then(work, work)
        writes.set(
            current,
            next.then(
                () => {},
                () => {},
            ),
        )
        return next
    }

    async function readRefresh(current: string): Promise<string | null> {
        const remembered = memory.get(current)
        if (remembered) return remembered
        return readStore(refreshKey(current), 'The device could not read the saved DroverHand session.')
    }

    async function saveRefresh(current: string, token: string, kept = persistOf(current)): Promise<boolean> {
        let saved = false
        await enqueue(current, async () => {
            if (kept !== persistOf(current)) return
            memory.set(current, token)
            if (!options.store) {
                saved = true
                return
            }
            if (await writeStore(refreshKey(current), token)) volatile.delete(current)
            else volatile.add(current)
            saved = true
        })
        return saved
    }

    async function forget(current: string) {
        persist.set(current, persistOf(current) + 1)
        memory.delete(current)
        volatile.delete(current)
        if (access?.origin === current) access = null
        await enqueue(current, () => removeStore(refreshKey(current)))
    }

    async function rememberOrigin(current: string): Promise<boolean> {
        if (options.mode !== 'device') return true
        let saved = false
        await enqueue(originKey(), async () => {
            saved = await writeStore(originKey(), current)
        })
        return saved
    }

    function deviceSessionOnly(current: string, originSaved: boolean) {
        return options.mode === 'device' && (volatile.has(current) || !originSaved)
    }

    async function forgetOrigin(current: string) {
        if (options.mode !== 'device' || !options.store) return
        let saved: string | null = null
        try {
            saved = parseStoredOrigin(await readStore(originKey(), 'The device could not read the saved DroverHand session.'))
        } catch {
            saved = null
        }
        if (saved && saved !== current) return
        await removeStore(originKey())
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
        hold = false,
        pin = false,
        headers?: Record<string, string>,
        wait = timeoutMs,
    ): Promise<HttpResult> {
        const stamp = hold ? holdNow() : null
        const bearer = anonymous ? null : await authorization(current)
        if (!pin) changed(current)
        if (stamp) checkHold(stamp)
        const antiforgery = bare ? null : await ensureAntiforgery(current, bearer, method, pin)
        if (stamp) checkHold(stamp)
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
            timeoutMs: wait,
            headers: allowedHeaders(path, headers),
        })
        if (!pin) changed(current)
        if (stamp) checkHold(stamp)
        for (const cookie of result.cookies) jar.store(current, cookie)
        return result
    }

    async function issue(current: string, pin = false) {
        const result = await raw('GET', current, '/api/antiforgery', undefined, true, false, false, pin)
        if (!tokenOf(current) && result.cookies.length === 0 && !options.readAntiforgery?.(current)) {
            throw new Error('DroverHand did not issue a request token.')
        }
    }

    async function ensureAntiforgery(current: string, bearer: string | null, method: string, pin = false): Promise<string | null> {
        if (bearer || method === 'GET' || method === 'HEAD') return null
        if (!tokenOf(current)) await issue(current, pin)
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
        const stamp = authEpoch
        const kept = persistOf(current)
        if (access?.origin === current) access = null
        const refreshToken = await readRefresh(current)
        if (!refreshToken) return null
        try {
            const result = await raw('POST', current, '/api/native/refresh', { refreshToken }, true, true, false, true)
            const issued = readTokens(result.value)
            if (!(await saveRefresh(current, issued.refreshToken, kept))) return null
            const next = { origin: current, token: issued.accessToken, expiresAt: now() + issued.expiresIn * 1000 }
            if (origin === current && stamp === authEpoch) access = next
            if (stamp !== authEpoch && origin === current) return null
            return next.token
        } catch (error) {
            if (error instanceof ApiError && error.status === 401) {
                if (kept === persistOf(current)) await forget(current)
                return null
            }
            throw error
        }
    }

    async function exchange(current: string): Promise<boolean> {
        await forget(current)
        const kept = persistOf(current)
        try {
            const result = await raw('POST', current, '/api/native/session', undefined, true)
            const issued = readTokens(result.value)
            if (!(await saveRefresh(current, issued.refreshToken, kept))) return false
            access = { origin: current, token: issued.accessToken, expiresAt: now() + issued.expiresIn * 1000 }
            return true
        } catch {
            return false
        }
    }

    function allowedOrigin(address: string): string {
        const parsed = parseOrigin(address)
        if (options.mode === 'browser') {
            const locked = lockedOrigin ?? origin
            if (locked && parsed !== locked) throw new Error(browserLocked)
        }
        return parsed
    }

    function bindOrigin(next: string) {
        const parsed = allowedOrigin(next)
        if (parsed === origin) return
        addressLoad += 1
        authEpoch += 1
        origin = parsed
        access = null
        person = null
        dropScope()
    }

    async function requestCode(address: string, path: '/api/password-reset/request' | '/api/register/start', email: string) {
        if (person) throw new Error('Sign out before requesting a code.')
        bindOrigin(address)
        if (!origin) throw new Error('Choose a server first.')
        const result = await raw('POST', origin, path, { email }, true, false, true)
        if (result.status !== 202) throw new Error('Code request was not confirmed.')
    }

    /** Sends credentials to a route that answers with a signed-in session and its cookies. */
    async function authenticate(path: '/api/sign-in' | '/api/setup' | '/api/register', credentials: object): Promise<WireSession> {
        if (!origin) throw new Error('Choose a server first.')
        const current = origin
        authEpoch += 1
        const stamp = authEpoch
        await issue(current)
        changed(current)
        if (stamp !== authEpoch) throw new Error('The session changed. Try again.')
        const result = await raw('POST', current, path, credentials, true, false, true)
        if (path === '/api/register' && result.status !== 201) throw new Error('Registration was not confirmed.')
        changed(current)
        if (stamp !== authEpoch) throw new Error('The session changed. Try again.')
        const signed = readSession(result.value)
        let sessionOnly = false
        if (options.mode === 'device') {
            const originSaved = await rememberOrigin(current)
            if (origin !== current || stamp !== authEpoch) throw new Error('The session changed. Try again.')
            const exchanged = await exchange(current)
            changed(current)
            if (stamp !== authEpoch) throw new Error('The session changed. Try again.')
            sessionOnly = !exchanged || deviceSessionOnly(current, originSaved)
            if (exchanged) jar.clear(current)
        }
        person = { ...signed, sessionOnly }
        dropScope()
        if (origin !== current || stamp !== authEpoch) throw new Error('The server changed before the request was sent.')
        return person
    }

    async function authorize(scope: SessionScope, method: string): Promise<SessionAuthorization | null> {
        let wanted: string
        try {
            wanted = parseOrigin(scope.origin)
        } catch {
            return null
        }
        if (wanted !== scope.origin) return null
        if (origin === wanted) {
            if (!person) return null
            if (person.userId !== scope.userId || person.email !== scope.email) return null
        }
        const bearer = await authorization(wanted)
        if (origin === wanted) {
            if (!person || person.userId !== scope.userId || person.email !== scope.email) return null
        } else if (options.mode === 'browser') {
            return null
        }
        if (bearer && access && access.origin !== wanted) return null
        if (options.mode === 'device' && !bearer && origin !== wanted && !jar.header(wanted) && !(await readRefresh(wanted))) {
            return null
        }
        const antiforgery =
            bearer || method === 'GET' || method === 'HEAD' ? null : await ensureAntiforgery(wanted, bearer, method, origin !== wanted)
        if (origin === wanted) {
            if (!person || person.userId !== scope.userId || person.email !== scope.email) return null
            if (access && access.origin !== wanted) return null
        } else if (options.mode === 'browser') {
            return null
        } else if (bearer && access && access.origin !== wanted) {
            return null
        }
        if (options.mode === 'browser') {
            if (origin !== wanted) return null
            return { bearer: null, cookie: null, antiforgery, credentials: 'include' }
        }
        return {
            bearer,
            cookie: bearer ? null : jar.header(wanted),
            antiforgery,
            credentials: 'omit',
        }
    }

    return {
        get mode() {
            return options.mode
        },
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
            bindOrigin(next)
        },
        async address(): Promise<string | null> {
            if (origin) return origin
            if (options.mode === 'browser') return lockedOrigin
            const stamp = ++addressLoad
            let saved: string | null
            try {
                saved = parseStoredOrigin(await readStore(originKey(), 'The device could not read the saved DroverHand session.'))
            } catch (error) {
                if (stamp !== addressLoad) return origin
                throw error
            }
            if (stamp !== addressLoad) return origin
            if (!saved) return null
            if (origin) return origin
            origin = saved
            return origin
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
        cookie(current = origin): string | null {
            if (!current || options.mode !== 'device') return null
            if (access?.origin === current) return null
            return jar.header(current)
        },
        authorize,
        /** Confirms a typed address is a DroverHand server. Reading this binds and remembers nothing. */
        async checkServer(address: string): Promise<{ address: string }> {
            return checkServerAddress({
                address,
                fetch: fetchImpl,
                timeoutMs: Math.min(timeoutMs, preflightTimeoutMs),
                lockedOrigin: options.mode === 'browser' ? (lockedOrigin ?? origin) : null,
            })
        },
        /** Asks whether a server has its first account. Reading this binds and remembers nothing. */
        async setupStatus(address: string): Promise<SetupStatus> {
            const target = allowedOrigin(address)
            try {
                const result = await sendHttp({
                    origin: target,
                    path: '/api/setup',
                    method: 'GET',
                    credentials: options.mode === 'browser' ? 'include' : 'omit',
                    fetch: fetchImpl,
                    timeoutMs,
                })
                return { open: true, requiresCode: readRequiresCode(result.value) }
            } catch (error) {
                if (error instanceof ApiError && error.status === 404) return { open: false, requiresCode: false }
                throw error
            }
        },
        async registrationStatus(address: string) {
            const target = allowedOrigin(address)
            try {
                const result = await sendHttp({
                    origin: target, path: '/api/register', method: 'GET',
                    credentials: 'omit', fetch: fetchImpl, timeoutMs,
                })
                if (result.status !== 200) throw new Error('Registration status was not confirmed.')
                return registrationStatus(result.value)
            } catch (error) {
                if (error instanceof ApiError && error.status === 404) return null
                throw error
            }
        },
        async register(address: string, body: Registration) {
            if (person) throw new Error('Sign out before registering.')
            bindOrigin(address)
            return authenticate('/api/register', body)
        },
        startRegistration: (address: string, email: string) => requestCode(address, '/api/register/start', email),
        requestPasswordReset: (address: string, email: string) => requestCode(address, '/api/password-reset/request', email),
        async resetPassword(address: string, body: PasswordReset) {
            if (person) throw new Error('Sign out before resetting a password.')
            bindOrigin(address)
            if (!origin) throw new Error('Choose a server first.')
            const current = origin
            const stamp = ++authEpoch
            await issue(current)
            if (stamp !== authEpoch) throw new Error('The session changed.')
            const result = await raw('POST', current, '/api/password-reset', body, true, false, true)
            if (result.status !== 204 || stamp !== authEpoch) throw new Error('Reset was not confirmed.')
            // The code has been consumed. Attempt one sign-in on the same origin.
            return authenticate('/api/sign-in', { email: body.email, password: body.newPassword }).catch(() => null)
        },
        async changePassword(body: PasswordChange) {
            if (!origin || !person || !spaceId) throw new Error('Sign in before changing your password.')
            const current = origin
            const stamp = holdNow()
            try {
                const result = await raw('POST', current, '/api/account/password', body, false, false, true)
                if (result.status !== 204) throw new Error('Password change was not confirmed.')
            } catch (error) {
                checkHold(stamp)
                throw error
            }
            // The new security stamp invalidates the old bearer and refresh ticket.
            // Exchange the renewed cookie once, keeping it in memory if exchange fails.
            if (options.mode === 'device') {
                authEpoch++
                const exchanged = await exchange(current)
                checkHold(stamp)
                if (exchanged) jar.clear(current)
                person.sessionOnly = !exchanged || volatile.has(current)
            }
            return { sessionOnly: person.sessionOnly }
        },
        async signIn(email: string, password: string): Promise<WireSession> {
            if (!email.trim() || !password) throw new Error('Enter an email and a password.')
            return authenticate('/api/sign-in', { email, password })
        },
        async createFirstAccount(
            email: string,
            displayName: string,
            password: string,
            setupCode: string | null,
        ): Promise<WireSession> {
            return authenticate('/api/setup', { email, displayName, password, setupCode })
        },
        async restore(): Promise<WireSession | null> {
            if (!origin) throw new Error('Choose a server first.')
            const current = origin
            const stamp = authEpoch
            try {
                const result = await raw('GET', current, '/api/session', undefined, false)
                changed(current)
                if (stamp !== authEpoch) return null
                const originSaved = await rememberOrigin(current)
                if (origin !== current || stamp !== authEpoch) return null
                person = { ...readSession(result.value), sessionOnly: deviceSessionOnly(current, originSaved) }
                return person
            } catch (error) {
                if (stamp !== authEpoch) return null
                if (!(error instanceof ApiError) || error.status !== 401) throw error
                if (options.mode === 'device') {
                    const renewed = await authorization(current, access?.token)
                    if (renewed && origin === current && stamp === authEpoch) {
                        try {
                            const result = await raw('GET', current, '/api/session', undefined, false)
                            changed(current)
                            if (stamp !== authEpoch) return null
                            const originSaved = await rememberOrigin(current)
                            if (origin !== current || stamp !== authEpoch) return null
                            person = { ...readSession(result.value), sessionOnly: deviceSessionOnly(current, originSaved) }
                            return person
                        } catch (retry) {
                            if (stamp !== authEpoch) return null
                            if (!(retry instanceof ApiError) || retry.status !== 401) throw retry
                        }
                    }
                }
                if (stamp !== authEpoch) return null
                person = null
                access = null
                return null
            }
        },
        async signOut() {
            const current = origin
            const bearer = current && options.mode === 'device' && access?.origin === current ? access.token : null
            const cookie = current && options.mode === 'device' && !bearer ? jar.header(current) : null
            let antiforgery: string | null = null
            if (current && !bearer) {
                try {
                    antiforgery = await ensureAntiforgery(current, null, 'POST')
                } catch {
                    antiforgery = tokenOf(current)
                }
            }
            authEpoch += 1
            access = null
            person = null
            dropScope()
            if (!current) return
            jar.clear(current)
            await forget(current)
            await enqueue(originKey(), () => forgetOrigin(current))
            try {
                await sendHttp({
                    origin: current,
                    path: '/api/sign-out',
                    method: 'POST',
                    bearer,
                    cookie,
                    antiforgery,
                    credentials: options.mode === 'browser' ? 'include' : 'omit',
                    fetch: fetchImpl,
                    timeoutMs,
                })
            } catch {
                // Local credentials already left, including when the server cannot be reached.
            }
        },
        async openStream(path: string, lastSeq: number | null, signal: AbortSignal) {
            const current = origin
            if (!current) throw new Error('Choose a server first.')
            const stamp = holdNow()
            const bearer = await authorization(current)
            changed(current)
            checkHold(stamp)
            const headers: Record<string, string> = {}
            if (typeof lastSeq === 'number') headers['Last-Event-ID'] = String(lastSeq)
            const opened = await openHttp({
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
            if (signal.aborted) {
                opened.release()
                throw signal.reason instanceof Error ? signal.reason : new Error('The request was cancelled.')
            }
            changed(current)
            checkHold(stamp)
            return opened
        },
        request(method: string, path: string, body?: unknown, headers?: Record<string, string>, wait?: number) {
            const current = origin
            if (!current) return Promise.reject(new Error('Choose a server first.'))
            return raw(method, current, path, body, false, false, true, false, headers, wait)
        },
    }
}

export type Session = ReturnType<typeof createSession>

const messagePath = /^\/api\/spaces\/[^/]+\/threads\/[^/]+\/messages$/

function allowedHeaders(path: string, headers?: Record<string, string>): Record<string, string> | undefined {
    if (!headers) return undefined
    const allowed: Record<string, string> = {}
    for (const [name, value] of Object.entries(headers)) {
        const preview = path === '/api/push/preview'
        const proof = name === 'Push-Preview-Key' && (preview || path === '/api/push/expo')
        if ((proof || (preview && name === 'Push-Reference')) && typeof value === 'string' && value) {
            allowed[name] = value
            continue
        }
        // A device's zone goes with a chat message only. Older servers ignore the header.
        if (name === 'Time-Zone' && messagePath.test(path) && /^[\w+/-]+$/.test(value)) {
            allowed[name] = value
            continue
        }
        if (name.toLowerCase() !== 'push-endpoint' || typeof value !== 'string' || !value) {
            throw new Error('The request could not be sent.')
        }
        allowed['Push-Endpoint'] = value
    }
    return allowed
}

function readRequiresCode(value: unknown): boolean {
    const required = value && typeof value === 'object' ? (value as Record<string, unknown>).requiresCode : undefined
    if (typeof required !== 'boolean') throw new Error('The server’s setup status could not be read.')
    return required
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
