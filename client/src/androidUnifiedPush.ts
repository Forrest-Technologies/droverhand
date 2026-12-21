import type { UnifiedPushHost, UnifiedPushNativeStatus, UnifiedPushRegistration } from './push/unifiedHost.ts'

export type AndroidUnifiedPushNative = {
    distributors?: () => Promise<unknown>
    status?: () => Promise<unknown>
    requestPermission?: () => Promise<unknown>
    register?: (distributor: string, vapid: string, origin: string, userId: string) => Promise<unknown>
    subscription?: () => Promise<unknown>
    markReported?: (endpoint: string) => Promise<void>
    unregister?: () => Promise<void>
    pendingWake?: () => Promise<unknown>
    clearPendingWake?: () => Promise<void>
}

export type AndroidUnifiedPushEvents = {
    addListener(event: string, handler: (data: unknown) => void): { remove(): void }
}

const unavailable = 'UnifiedPush is not available on this host.'

export function createAndroidUnifiedPushHost(native: AndroidUnifiedPushNative | undefined): UnifiedPushHost {
    const present = Boolean(native?.distributors && native.status && native.register && native.unregister)
    return {
        available: () => present,
        async distributors() {
            if (!native?.distributors) throw new Error(unavailable)
            return readDistributors(await native.distributors())
        },
        async status() {
            if (!native?.status) {
                return { available: false, permission: 'unavailable', installed: false }
            }
            return readStatus(await native.status())
        },
        async requestPermission() {
            if (!native?.requestPermission) throw new Error(unavailable)
            const result = await native.requestPermission()
            if (!result || typeof result !== 'object' || Array.isArray(result)) throw new Error(unavailable)
            const permission = (result as { permission?: unknown }).permission
            return typeof permission === 'string' ? permission : 'denied'
        },
        async register(distributor, vapid, origin, userId) {
            if (!native?.register) throw new Error(unavailable)
            return readRegistration(await native.register(distributor, vapid, origin, userId))
        },
        async subscription() {
            if (!native?.subscription) return null
            const value = await native.subscription()
            if (value == null) return null
            return readRegistration(value)
        },
        async markReported(endpoint) {
            if (typeof native?.markReported === 'function') await native.markReported(endpoint)
        },
        async unregister() {
            if (typeof native?.unregister === 'function') await native.unregister()
        },
        async readPendingWake() {
            if (typeof native?.pendingWake !== 'function') return {}
            return native.pendingWake()
        },
        async clearPendingWake() {
            if (typeof native?.clearPendingWake === 'function') await native.clearPendingWake()
        },
    }
}

export function startAndroidUnifiedPush(
    request: (action: string, args?: Record<string, unknown>) => Promise<unknown>,
    native: AndroidUnifiedPushNative | undefined,
    events?: AndroidUnifiedPushEvents,
): () => void {
    const stops: Array<() => void> = []
    const open = (data: unknown) => {
        void request('openNotification', { data }).catch(() => {})
    }
    const rotate = () => {
        void request('rotateNotifications').catch(() => {})
    }
    const gone = () => {
        void request('syncNotifications').catch(() => {})
    }
    if (events) {
        const wake = events.addListener('droverUnifiedPushWake', open)
        const rotated = events.addListener('droverUnifiedPushRotated', rotate)
        const lost = events.addListener('droverUnifiedPushGone', gone)
        stops.push(() => wake.remove(), () => rotated.remove(), () => lost.remove())
    }
    if (native) {
        void native.pendingWake?.().then((data) => {
            if (data && typeof data === 'object' && Object.keys(data as object).length > 0) open(data)
        }).catch(() => {})
    }
    return () => {
        for (const stop of stops) stop()
    }
}

function readDistributors(value: unknown): { id: string; name: string }[] {
    if (!Array.isArray(value)) return []
    const distributors: { id: string; name: string }[] = []
    for (const item of value) {
        if (!item || typeof item !== 'object' || Array.isArray(item)) continue
        const record = item as { id?: unknown; name?: unknown }
        if (typeof record.id !== 'string' || typeof record.name !== 'string') continue
        distributors.push({ id: record.id, name: record.name })
    }
    return distributors
}

function readStatus(value: unknown): UnifiedPushNativeStatus {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        return { available: false, permission: 'unavailable', installed: false }
    }
    const record = value as Record<string, unknown>
    return {
        available: record.available === true,
        permission: typeof record.permission === 'string' ? record.permission : 'unavailable',
        selected: typeof record.selected === 'string' ? record.selected : undefined,
        installed: record.installed === true,
        endpoint: typeof record.endpoint === 'string' ? record.endpoint : undefined,
        reported: typeof record.reported === 'string' ? record.reported : undefined,
        unreported: record.unreported === true,
    }
}

function readRegistration(value: unknown): UnifiedPushRegistration {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('This device could not register for notifications.')
    }
    const record = value as Record<string, unknown>
    if (typeof record.endpoint !== 'string' || typeof record.publicKey !== 'string' || typeof record.authSecret !== 'string') {
        throw new Error('This device could not register for notifications.')
    }
    return { endpoint: record.endpoint, publicKey: record.publicKey, authSecret: record.authSecret }
}
