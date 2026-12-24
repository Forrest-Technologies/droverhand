import { newUuid } from '../uuid.ts'
import { isUuid } from '../chatCards.ts'
import { ApiError } from '../http.ts'
import type { PushOwner } from './store.ts'
import { chatPath, readWebWake, sameOriginChatUrl, type WebWakeDecision } from './webWake.ts'
import {
    createBrowserWebPushHost,
    ownerOf,
    type WebPushHost,
    type WebPushPermission,
    type WebPushRegistration,
    type WebPushSubscription,
} from './webHost.ts'

export type WebPushStatus = 'unconfigured' | 'signed-out' | 'off' | 'on'

export type WebPushState = {
    status: WebPushStatus
    problem: string | null
    available: boolean
    permission: Exclude<WebPushPermission, 'default'> | 'undetermined'
}

export type WebPushSession = {
    origin: string | null
    person: { userId: string; spaces?: { id: string }[] } | null
    request(method: string, path: string, body?: unknown): Promise<{ status: number; value: unknown }>
}

export type WebPushOptions = {
    session: WebPushSession
    host?: WebPushHost
}

export type WebNotificationOpen = {
    refreshInbox: boolean
    path?: string
}

const unconfigured = 'This browser cannot turn notifications on yet.'
const signedOut = 'Sign in before continuing.'
const homeScreen = 'Add DroverHand to the Home Screen before turning notifications on.'
const blocked = 'Allow notifications for DroverHand in this browser, then check again.'
const refused = 'Notifications could not be turned on for this browser.'
const unreachable = 'Couldn’t connect. Try again.'
const missingWorker = 'This browser cannot turn notifications on yet.'

export function createWebPush(options: WebPushOptions) {
    const host = options.host ?? createBrowserWebPushHost()
    let chain = Promise.resolve()
    // Prepare the public key when opening Settings so enable can keep the browser gesture.
    let prepared: { owner: PushOwner; key: Uint8Array } | null = null

    function run<T>(work: () => Promise<T>): Promise<T> {
        const owner = ownerNow()
        const next = chain.then(() => {
            requireOwner(owner)
            return work()
        })
        chain = next.then(
            () => undefined,
            () => undefined,
        )
        return next
    }

    function ownerNow(): PushOwner | null {
        return ownerOf(options.session.origin, options.session.person?.userId)
    }

    function requireOwner(owner: PushOwner | null): void {
        const current = ownerNow()
        if (current?.origin !== owner?.origin || current?.userId !== owner?.userId) {
            throw new Error('The session changed. Try again.')
        }
    }

    function permission(): WebPushState['permission'] {
        if (host.needsHomeScreen() || !host.supported()) return 'unavailable'
        const value = host.permission()
        return value === 'default' ? 'undetermined' : value
    }

    async function availability(): Promise<{ available: boolean; problem: string | null }> {
        if (host.needsHomeScreen()) return { available: false, problem: homeScreen }
        if (!host.supported()) return { available: false, problem: unconfigured }
        if (!(await host.registration())) return { available: false, problem: missingWorker }
        return { available: true, problem: null }
    }

    async function stateNow(problem: string | null = null): Promise<WebPushState> {
        const current = permission()
        const ready = await availability()
        const owner = ownerNow()
        if (!ready.available) {
            return { status: 'unconfigured', problem: problem ?? ready.problem, available: false, permission: current }
        }
        if (!owner) {
            return { status: 'signed-out', problem: problem ?? signedOut, available: true, permission: current }
        }
        if (await host.consent.consented(owner) && (await serverOn(owner))) {
            return { status: 'on', problem, available: true, permission: current }
        }
        return { status: 'off', problem, available: true, permission: current }
    }

    async function serverOn(owner: PushOwner): Promise<boolean> {
        const registration = await host.registration()
        const subscription = registration ? await registration.getSubscription().catch(() => null) : null
        const endpoint = subscription?.endpoint ?? (await host.consent.endpoint(owner))
        if (!endpoint) return false
        try {
            const result = await options.session.request('POST', '/api/push/device/state', { endpoint })
            const value = result.value
            if (!value || typeof value !== 'object' || Array.isArray(value)) return false
            const record = value as { on?: unknown; accountId?: unknown }
            return record.on === true && record.accountId === owner.userId
        } catch (error) {
            if (error instanceof ApiError && error.status === 401) return false
            throw failure(error)
        }
    }

    async function publicKey(): Promise<Uint8Array> {
        try {
            const result = await options.session.request('GET', '/api/push/key')
            const value = result.value
            if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(unconfigured)
            const record = value as { publicKey?: unknown }
            if (typeof record.publicKey !== 'string' || !record.publicKey) {
                throw new Error(unconfigured)
            }
            return decodeBase64Url(record.publicKey)
        } catch (error) {
            if (error instanceof Error && error.name === 'Error' && !(error instanceof ApiError)) throw error
            throw failure(error)
        }
    }

    async function currentRegistration(): Promise<WebPushRegistration> {
        const registration = await host.registration()
        if (!registration) throw new Error(missingWorker)
        return registration
    }

    async function subscribe(registration: WebPushRegistration, key: Uint8Array): Promise<WebPushSubscription> {
        let subscription = await registration.getSubscription()
        if (subscription && !sameKey(subscription.applicationServerKey, key)) {
            await subscription.unsubscribe().catch(() => false)
            subscription = null
        }
        return subscription ?? (await registration.subscribe(key))
    }

    async function register(owner: PushOwner, subscription: WebPushSubscription, previous: string | null): Promise<void> {
        const device = {
            endpoint: subscription.endpoint,
            publicKey: subscription.publicKey,
            authSecret: subscription.authSecret,
        }
        try {
            if (previous && previous !== subscription.endpoint) {
                await options.session.request('POST', '/api/push/device/move', {
                    previousEndpoint: previous,
                    device,
                })
            } else {
                await options.session.request('PUT', '/api/push/device', device)
            }
        } catch (error) {
            throw failure(error)
        }
        const current = ownerNow()
        if (!current || current.origin !== owner.origin || current.userId !== owner.userId) {
            await host.consent.forget(owner).catch(() => {})
            throw new Error('The session changed. Try again.')
        }
        await host.consent.rememberEndpoint(owner, subscription.endpoint)
        await host.consent.remember(owner)
        trackFocus(owner, subscription.endpoint)
    }

    let stopFocus: (() => void) | undefined
    const tab = newUuid()
    let pending = Promise.resolve()
    function trackFocus(owner: PushOwner, endpoint: string) {
        stopFocus?.()
        stopFocus = host.watchFocus?.(active => {
            // Preserve focus/blur order even if a request is slow.
            pending = pending.then(async () => {
                requireOwner(owner)
                await options.session.request('POST', `/api/push/device/focus?tab=${tab}&active=${active}`, { endpoint })
            }).catch(() => {})
        })
    }

    async function forgetServer(endpoint: string): Promise<void> {
        try {
            await options.session.request('POST', '/api/push/device/off', { endpoint })
        } catch (error) {
            if (error instanceof ApiError && (error.status === 404 || error.status === 401)) return
            throw failure(error)
        }
    }

    async function drop(owner: PushOwner | null): Promise<void> {
        if (!owner) return
        const registration = await host.registration().catch(() => null)
        const subscription = registration ? await registration.getSubscription().catch(() => null) : null
        const endpoint = subscription?.endpoint ?? (await host.consent.endpoint(owner).catch(() => null))
        if (endpoint && ownerNow()?.origin === owner.origin && ownerNow()?.userId === owner.userId) {
            await forgetServer(endpoint)
        }
        stopFocus?.()
        stopFocus = undefined
        if (subscription) await subscription.unsubscribe().catch(() => false)
        await host.consent.forget(owner)
    }

    async function authorize(wakeThread: string, wakeUser: string, kind: string): Promise<string | undefined> {
        const owner = ownerNow()
        const origin = options.session.origin
        if (!owner || !origin || owner.userId !== wakeUser) return undefined
        const registration = await host.registration()
        const subscription = registration ? await registration.getSubscription().catch(() => null) : null
        if (!subscription) return undefined
        const query = new URLSearchParams({ kind, thread: wakeThread, user: wakeUser })
        try {
            const wake = await options.session.request('GET', `/api/push/wake?${query}`)
            const value = wake.value
            if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
            const record = value as { threadId?: unknown; spaceId?: unknown }
            if (record.threadId !== wakeThread || typeof record.spaceId !== 'string' || !isUuid(record.spaceId)) {
                return undefined
            }
            if (!options.session.person?.spaces?.some((space) => space.id === record.spaceId)) return undefined
            const thread = await options.session.request(
                'GET',
                `/api/spaces/${record.spaceId}/threads/${wakeThread}`,
            )
            const opened = thread.value
            if (!opened || typeof opened !== 'object' || Array.isArray(opened)) return undefined
            if ((opened as { id?: unknown }).id !== wakeThread) return undefined
            return sameOriginChatUrl(origin, wakeThread) ?? undefined
        } catch {
            return undefined
        }
    }

    return {
        state(): Promise<WebPushState> {
            return run(async () => {
                prepared = null
                const owner = ownerNow()
                const state = await stateNow()
                if (!owner || state.status !== 'off' || state.permission === 'denied') return state
                try {
                    const key = await publicKey()
                    requireOwner(owner)
                    prepared = { owner, key }
                    return state
                } catch (error) {
                    if (!(error instanceof Error) || error.message !== unconfigured) throw error
                    return { ...state, status: 'unconfigured', available: false, problem: unconfigured }
                }
            })
        },
        /** Records consent, asks for permission, then registers. Never called at launch. */
        enable(): Promise<WebPushState> {
            return run(async () => {
                const owner = ownerNow()
                if (!owner) return stateNow(signedOut)
                const prior = prepared
                prepared = null
                let key: Uint8Array
                if (prior && prior.owner.origin === owner.origin && prior.owner.userId === owner.userId) {
                    key = prior.key
                } else {
                    const ready = await availability()
                    if (!ready.available) return stateNow(ready.problem)
                    key = await publicKey()
                    requireOwner(owner)
                }
                const granted = await host.requestPermission()
                requireOwner(owner)
                if (granted !== 'granted') return stateNow(granted === 'denied' ? blocked : refused)
                const registration = await currentRegistration()
                const previous = await host.consent.endpoint(owner)
                const existing = await registration.getSubscription()
                if (existing && previous && existing.endpoint !== previous) {
                    await existing.unsubscribe().catch(() => false)
                } else if (existing && !(await host.consent.consented(owner))) {
                    await existing.unsubscribe().catch(() => false)
                }
                const subscription = await subscribe(registration, key)
                requireOwner(owner)
                await register(owner, subscription, previous && previous !== subscription.endpoint ? previous : null)
                return stateNow()
            })
        },
        disable(): Promise<WebPushState> {
            return run(async () => {
                await drop(ownerNow())
                return stateNow()
            })
        },
        /**
         * Call before sign-out or an account switch, while the current session can still authenticate.
         * Forgets consent for that origin and user even when the server cannot be reached.
         */
        leave(): Promise<void> {
            prepared = null
            stopFocus?.()
            stopFocus = undefined
            return run(async () => {
                const owner = ownerNow()
                try {
                    await drop(owner)
                } catch {
                    if (owner) {
                        const registration = await host.registration().catch(() => null)
                        const subscription = registration ? await registration.getSubscription().catch(() => null) : null
                        if (subscription) await subscription.unsubscribe().catch(() => false)
                        await host.consent.forget(owner).catch(() => {})
                    }
                }
            })
        },
        rotate(): Promise<WebPushState> {
            return run(() => syncNow())
        },
        sync(): Promise<WebPushState> {
            return run(() => syncNow())
        },
        readWake(data: unknown): WebWakeDecision {
            return readWebWake(data, ownerNow() !== null)
        },
        async open(data: unknown): Promise<WebNotificationOpen> {
            const decision = readWebWake(data, ownerNow() !== null)
            if (!decision.refreshInbox) return { refreshInbox: false }
            const path = await authorize(decision.wake.thread, decision.wake.user, decision.wake.kind)
            return path ? { refreshInbox: true, path: chatPath(decision.wake.thread) ?? undefined } : { refreshInbox: true }
        },
    }

    async function syncNow(): Promise<WebPushState> {
        const ready = await availability()
        if (!ready.available) return stateNow(ready.problem)
        const owner = ownerNow()
        if (!owner) return stateNow(signedOut)
        if (!(await host.consent.consented(owner))) return stateNow()
        if (host.permission() !== 'granted') return stateNow()
        const key = await publicKey()
        const registration = await currentRegistration()
        const previous = await host.consent.endpoint(owner)
        const subscription = await subscribe(registration, key)
        if ((await host.consent.endpoint(owner)) === subscription.endpoint && (await serverOn(owner))) {
            requireOwner(owner)
            trackFocus(owner, subscription.endpoint)
            return stateNow()
        }
        await register(owner, subscription, previous && previous !== subscription.endpoint ? previous : null)
        return stateNow()
    }
}

function sameKey(current: ArrayBuffer | null, wanted: Uint8Array): boolean {
    if (!current) return false
    const bytes = new Uint8Array(current)
    return bytes.length === wanted.length && bytes.every((value, index) => value === wanted[index])
}

function decodeBase64Url(text: string): Uint8Array {
    const base64 = text.replace(/-/g, '+').replace(/_/g, '/')
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4)
    const decode = (globalThis as { atob?: (value: string) => string }).atob
    if (!decode) throw new Error(unconfigured)
    return Uint8Array.from(decode(padded), (character) => character.charCodeAt(0))
}

function failure(error: unknown): Error {
    if (error instanceof ApiError) {
        if (error.status === 401) return new Error('Sign in again.')
        if (error.status === 404 || error.status === 501 || error.status === 503) return new Error(unconfigured)
        if (error.status === 0) return new Error(unreachable)
        return new Error(refused)
    }
    if (error instanceof Error && known(error.message)) return error
    return new Error(unreachable)
}

function known(message: string): boolean {
    return (
        message === unconfigured ||
        message === missingWorker ||
        message === homeScreen ||
        message === blocked ||
        message === refused ||
        message === 'The session changed. Try again.' ||
        message === 'The server changed before the request was sent.' ||
        message === 'This request belongs to another account.' ||
        message === 'Choose a server first.' ||
        message === 'Sign in again.'
    )
}
