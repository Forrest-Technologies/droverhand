import { createAndroidNativeFetch, type AndroidStreamingNative } from './androidLiveEntry.ts'
import type { Request } from './client.ts'
import {
    expoNativeConfigured,
    expoNativeDenied,
    expoNativeHost,
    expoNativeRegisterFailed,
    expoNativeUnavailable,
    expoPushTokenUrl,
    readExpoNativeStatus,
    type ExpoNativeFetch,
    type ExpoNativeHost,
} from './expoNative.ts'
import {
    exchangeExpoPushToken,
    registerExpoNativeDevice,
    requestExpoNativePermission,
} from './expoNativeRegistration.ts'
import type { ExpoPushOptions } from './push/index.ts'

export type AndroidPushNative = ExpoNativeHost & {
    projectId?: string
    pendingWake?: () => Promise<unknown>
    clearPendingWake?: () => Promise<void>
}

export type AndroidPushOptions = Pick<ExpoPushOptions, 'configured' | 'readToken' | 'createInstallationId'> & {
    requestPermission(): Promise<void>
    readNativeStatus(): Promise<{ available: boolean; permission: string; reason: string }>
    readPendingWake(): Promise<unknown>
    clearPendingWake(): Promise<void>
}

export type AndroidPushEvents = {
    addListener(event: string, handler: (data: unknown) => void): { remove(): void }
}

export function androidExpoProjectId(native: AndroidPushNative | undefined): string {
    const value = native?.projectId
    return typeof value === 'string' ? value.trim() : ''
}

/** Expo token exchange over the Android streaming HTTP port. Never uses React Native fetch. */
export function createAndroidExpoFetch(native: AndroidStreamingNative | undefined): ExpoNativeFetch {
    const send = createAndroidNativeFetch(native)
    return async (url, init) => {
        if (url !== expoPushTokenUrl) throw new Error(expoNativeRegisterFailed)
        const response = await send(url, {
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
}

/** Host push ports. A missing project UUID stays unconfigured and never prompts. */
export function androidPushOptions(
    native: AndroidPushNative | undefined = expoNativeHost() as AndroidPushNative | undefined,
    send?: ExpoNativeFetch,
): AndroidPushOptions {
    return {
        configured: expoNativeConfigured(),
        createInstallationId: native?.createInstallationId?.bind(native),
        async readToken() {
            if (!send) throw new Error(expoNativeUnavailable)
            const device = await registerExpoNativeDevice(native)
            if (device.type !== 'android') throw new Error(expoNativeRegisterFailed)
            const token = await exchangeExpoPushToken(device, undefined, send)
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
export function startAndroidPush(
    request: Request,
    native: AndroidPushNative | undefined,
    events?: AndroidPushEvents,
): () => void {
    const stops: Array<() => void> = []
    const open = (data: unknown) => {
        void request('openNotification', { data }).catch(() => {})
    }
    const rotate = () => {
        void request('rotateNotifications').catch(() => {})
    }
    if (events) {
        const wake = events.addListener('droverPushWake', open)
        const rotated = events.addListener('droverPushRotated', rotate)
        stops.push(() => wake.remove(), () => rotated.remove())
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
