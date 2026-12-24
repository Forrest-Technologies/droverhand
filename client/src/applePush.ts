import { appleFetch } from './appleFetch.ts'
import type { Request } from './client.ts'
import {
    expoNativeConfigured,
    expoNativeDenied,
    expoNativeHost,
    readExpoNativeStatus,
    type ExpoNativeFetch,
    type ExpoNativeHost,
} from './expoNative.ts'
import { registerExpoNative, requestExpoNativePermission } from './expoNativeRegistration.ts'
import type { ExpoPushOptions } from './push/index.ts'

export type ApplePushNative = ExpoNativeHost & {
    previews?: boolean
    projectId?: string
    pendingWake?: () => Promise<unknown>
    clearPendingWake?: () => Promise<void>
}

export type ApplePushOptions = Pick<ExpoPushOptions, 'configured' | 'readToken' | 'createInstallationId' | 'createPreviewKey'> & {
    requestPermission(): Promise<void>
    readNativeStatus(): Promise<{ available: boolean; permission: string; reason: string }>
    readPendingWake(): Promise<unknown>
    clearPendingWake(): Promise<void>
}

const appleExpoFetch: ExpoNativeFetch = async (url, init) => {
    const response = await appleFetch(url, {
        method: init.method,
        headers: new Headers(init.headers),
        body: init.body,
        redirect: 'manual',
        credentials: 'omit',
        signal: AbortSignal.timeout(15_000),
    })
    return {
        ok: response.ok,
        status: response.status,
        async json() {
            const text = await response.text()
            return text ? JSON.parse(text) : null
        },
    }
}

export function appleExpoProjectId(native: ApplePushNative | undefined): string {
    const value = native?.projectId
    return typeof value === 'string' ? value.trim() : ''
}

/** Host push ports. A missing project UUID stays unconfigured and never prompts. */
export function applePushOptions(native: ApplePushNative | undefined = expoNativeHost() as ApplePushNative | undefined): ApplePushOptions {
    return {
        configured: expoNativeConfigured(),
        createPreviewKey: native?.previews ? native.createInstallationId?.bind(native) : undefined,
        createInstallationId: native?.createInstallationId?.bind(native),
        async readToken() {
            const token = await registerExpoNative(native, undefined, appleExpoFetch)
            return token.data
        },
        async requestPermission() {
            const status = await requestExpoNativePermission(native)
            if (status.permission !== 'granted') throw new Error(status.reason || expoNativeDenied)
        },
        async readNativeStatus() {
            const status = await readExpoNativeStatus(native)
            return { available: status.available, permission: status.permission, reason: status.reason }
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

/**
 * After the live transport is bound, taps refresh the inbox through the signed-in
 * session. Rotation re-registers only when this account already opted in.
 */
export function startApplePush(
    request: Request,
    native: ApplePushNative,
    events: { addListener(name: string, listener: (data: unknown) => void): { remove(): void } },
): () => void {
    const stops: Array<() => void> = []
    const open = (data: unknown) => {
        void request('openNotification', { data }).catch(() => {})
    }
    const rotate = () => {
        void request('rotateNotifications').catch(() => {})
    }
    const wake = events.addListener('droverPushWake', open)
    const rotated = events.addListener('droverPushRotated', rotate)
    stops.push(() => wake.remove(), () => rotated.remove())
    void native.pendingWake?.().then((data) => {
        if (data && typeof data === 'object' && Object.keys(data as object).length > 0) open(data)
    }).catch(() => {})
    return () => {
        for (const stop of stops) stop()
    }
}
