import { parseOrigin } from '../origin.ts'
import { readOwner, type PushOwner } from './store.ts'

export type WebPushPermission = 'granted' | 'denied' | 'default' | 'unavailable'

export type WebPushSubscription = {
    endpoint: string
    publicKey: string
    authSecret: string
    applicationServerKey: ArrayBuffer | null
    unsubscribe(): Promise<boolean>
}

export type WebPushRegistration = {
    getSubscription(): Promise<WebPushSubscription | null>
    subscribe(applicationServerKey: Uint8Array): Promise<WebPushSubscription>
}

export type WebPushConsentStore = {
    consented(owner: PushOwner): Promise<boolean>
    remember(owner: PushOwner): Promise<void>
    forget(owner: PushOwner): Promise<void>
    endpoint(owner: PushOwner): Promise<string | null>
    rememberEndpoint(owner: PushOwner, endpoint: string): Promise<void>
}

export type WebPushHost = {
    watchFocus?(report: (active: boolean) => void): () => void
    supported(): boolean
    permission(): WebPushPermission
    /** Ask the browser. Call only from enable, after the person turns notifications on. */
    requestPermission(): Promise<WebPushPermission>
    needsHomeScreen(): boolean
    /** Existing registration only. Never registers a worker. */
    registration(): Promise<WebPushRegistration | null>
    consent: WebPushConsentStore
}

type BrowserPushSubscription = {
    endpoint: string
    options?: { applicationServerKey?: ArrayBuffer | null }
    toJSON(): { endpoint?: string; keys?: { p256dh?: string; auth?: string } }
    unsubscribe(): Promise<boolean>
}

type BrowserPushManager = {
    getSubscription(): Promise<BrowserPushSubscription | null>
    subscribe(options: { userVisibleOnly: boolean; applicationServerKey: Uint8Array }): Promise<BrowserPushSubscription>
}

type BrowserRegistration = {
    pushManager?: BrowserPushManager
}

type FocusEvents = {
    addEventListener(name: string, listener: () => void): void
    removeEventListener(name: string, listener: () => void): void
}

type BrowserNavigator = {
    serviceWorker?: {
        getRegistration?(scope?: string): Promise<BrowserRegistration | undefined>
    }
    userAgent?: string
    platform?: string
    maxTouchPoints?: number
    standalone?: boolean
}

type BrowserNotification = {
    permission?: string
    requestPermission(): Promise<string>
}

type StorageLike = {
    getItem(key: string): string | null
    setItem(key: string, value: string): void
    removeItem(key: string): void
}

const memory = new Map<string, string>()

export function memoryWebPushConsent(): WebPushConsentStore {
    return consentStore({
        getItem: (key) => memory.get(key) ?? null,
        setItem: (key, value) => {
            memory.set(key, value)
        },
        removeItem: (key) => {
            memory.delete(key)
        },
    })
}

export function createBrowserWebPushHost(storage?: StorageLike): WebPushHost {
    const consent = consentStore(storage ?? browserStorage() ?? memoryStorage())
    return {
        watchFocus(report) {
            const { window: browser, document: page } = globalThis as {
                window?: FocusEvents
                document?: FocusEvents & { visibilityState: string; hasFocus(): boolean }
            }
            if (!page || !browser) return () => {}
            let timer: ReturnType<typeof setInterval> | undefined
            function update() {
                const active = page?.visibilityState === 'visible' && page.hasFocus()
                if (active === (timer !== undefined)) return
                if (active) timer = setInterval(() => report(true), 15_000)
                else {
                    clearInterval(timer)
                    timer = undefined
                }
                report(active)
            }
            browser.addEventListener('focus', update)
            browser.addEventListener('blur', update)
            page.addEventListener('visibilitychange', update)
            update()
            return () => {
                clearInterval(timer)
                browser.removeEventListener('focus', update)
                browser.removeEventListener('blur', update)
                page.removeEventListener('visibilitychange', update)
            }
        },
        supported() {
            const nav = browserNavigator()
            return Boolean(nav?.serviceWorker && browserPushManager() && browserNotification())
        },
        permission() {
            const notification = browserNotification()
            if (!notification) return 'unavailable'
            return readPermission(notification.permission)
        },
        async requestPermission() {
            const notification = browserNotification()
            if (!notification) return 'unavailable'
            try {
                return readPermission(await notification.requestPermission())
            } catch {
                return 'denied'
            }
        },
        needsHomeScreen() {
            return isAppleTouchDevice() && !isInstalled()
        },
        async registration() {
            const worker = browserNavigator()?.serviceWorker
            if (!worker?.getRegistration) return null
            try {
                const registration = (await worker.getRegistration('/')) ?? (await worker.getRegistration())
                const manager = registration?.pushManager
                if (!manager) return null
                return wrapRegistration(manager)
            } catch {
                return null
            }
        },
        consent,
    }
}

function wrapRegistration(manager: BrowserPushManager): WebPushRegistration {
    return {
        async getSubscription() {
            const current = await manager.getSubscription()
            return current ? wrapSubscription(current) : null
        },
        async subscribe(applicationServerKey) {
            const created = await manager.subscribe({ userVisibleOnly: true, applicationServerKey })
            return wrapSubscription(created)
        },
    }
}

function wrapSubscription(subscription: BrowserPushSubscription): WebPushSubscription {
    const json = subscription.toJSON()
    const publicKey = json.keys?.p256dh
    const authSecret = json.keys?.auth
    if (typeof json.endpoint !== 'string' || typeof publicKey !== 'string' || typeof authSecret !== 'string') {
        throw new Error('This browser did not give a usable push subscription.')
    }
    return {
        endpoint: json.endpoint,
        publicKey,
        authSecret,
        applicationServerKey: subscription.options?.applicationServerKey ?? null,
        unsubscribe: () => subscription.unsubscribe(),
    }
}

function consentStore(storage: StorageLike): WebPushConsentStore {
    return {
        async consented(owner) {
            return storage.getItem(consentKey(owner)) === 'on'
        },
        async remember(owner) {
            storage.setItem(consentKey(owner), 'on')
        },
        async forget(owner) {
            storage.removeItem(consentKey(owner))
            storage.removeItem(endpointKey(owner))
        },
        async endpoint(owner) {
            return storage.getItem(endpointKey(owner))
        },
        async rememberEndpoint(owner, endpoint) {
            storage.setItem(endpointKey(owner), endpoint)
        },
    }
}

function consentKey(owner: PushOwner): string {
    return `drover.push.web.consent:${segment(owner.origin)}:${segment(owner.userId)}`
}

function endpointKey(owner: PushOwner): string {
    return `drover.push.web.endpoint:${segment(owner.origin)}:${segment(owner.userId)}`
}

function segment(value: string): string {
    return encodeURIComponent(value)
}

function readPermission(value: string | undefined): WebPushPermission {
    if (value === 'granted' || value === 'denied' || value === 'default') return value
    return 'unavailable'
}

function browserNavigator(): BrowserNavigator | undefined {
    return (globalThis as { navigator?: BrowserNavigator }).navigator
}

function browserNotification(): BrowserNotification | undefined {
    const notification = (globalThis as { Notification?: BrowserNotification }).Notification
    return notification?.requestPermission ? notification : undefined
}

function browserPushManager(): unknown {
    return (globalThis as { PushManager?: unknown }).PushManager
}

export function browserStorage(): StorageLike | undefined {
    try {
        const storage = (globalThis as { localStorage?: StorageLike }).localStorage
        if (!storage?.getItem || !storage.setItem || !storage.removeItem) return undefined
        return storage
    } catch {
        return undefined
    }
}

function memoryStorage(): StorageLike {
    const values = new Map<string, string>()
    return {
        getItem: (key) => values.get(key) ?? null,
        setItem: (key, value) => {
            values.set(key, value)
        },
        removeItem: (key) => {
            values.delete(key)
        },
    }
}

function isAppleTouchDevice(): boolean {
    const nav = browserNavigator()
    const agent = nav?.userAgent ?? ''
    return /iPad|iPhone|iPod/.test(agent) || (nav?.platform === 'MacIntel' && (nav.maxTouchPoints ?? 0) > 1)
}

function isInstalled(): boolean {
    const matchMedia = (globalThis as { matchMedia?: (query: string) => { matches?: boolean } }).matchMedia
    const standalone = browserNavigator()?.standalone === true
    return Boolean(matchMedia?.('(display-mode: standalone)').matches) || standalone
}

export function ownerOf(origin: string | null, userId: string | null | undefined): PushOwner | null {
    if (!origin || !userId) return null
    try {
        const parsed = parseOrigin(origin)
        if (parsed !== origin) return null
        return readOwner(parsed, userId)
    } catch {
        return null
    }
}
