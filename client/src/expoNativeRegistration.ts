import {
    expoNativeConfig,
    expoNativeDenied,
    expoNativeHost,
    expoNativePermissionNeeded,
    expoNativeRegisterFailed,
    expoNativeUnavailable,
    expoNativeUnconfigured,
    expoPushTokenUrl,
    expoPushTokenValid,
    readExpoNativeStatus,
    type ExpoNativeConfig,
    type ExpoNativeDeviceToken,
    type ExpoNativeFetch,
    type ExpoNativeHost,
    type ExpoNativeStatus,
    type ExpoPushToken,
} from './expoNative.ts'

export {
    bindExpoNative,
    expoNativeConfig,
    expoNativeConfigured,
    expoPushTokenUrl,
    readExpoNativeStatus,
} from './expoNative.ts'
export type {
    ExpoNativeConfig,
    ExpoNativeDeviceToken,
    ExpoNativeHost,
    ExpoNativeStatus,
    ExpoPushToken,
} from './expoNative.ts'

function requireConfigured(config: ExpoNativeConfig) {
    if (!config.projectId || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(config.projectId)) {
        throw new Error(expoNativeUnconfigured)
    }
}

/** Reads registration state. Never prompts and never contacts Expo. */
export async function expoNativeStatus(
    native: ExpoNativeHost | undefined = expoNativeHost(),
    config: ExpoNativeConfig = expoNativeConfig(),
): Promise<ExpoNativeStatus> {
    return readExpoNativeStatus(native, config)
}

/** Asks for notification permission. Call only after the person turns notifications on. */
export async function requestExpoNativePermission(
    native: ExpoNativeHost | undefined = expoNativeHost(),
    config: ExpoNativeConfig = expoNativeConfig(),
): Promise<ExpoNativeStatus> {
    requireConfigured(config)
    const status = await readExpoNativeStatus(native, config)
    if (!status.available || !native) throw new Error(status.reason || expoNativeUnavailable)
    const result = await native.requestPermission()
    const next = await readExpoNativeStatus(native, config)
    if (result.permission === 'denied' || next.permission === 'denied') {
        return { ...next, permission: 'denied', reason: expoNativeDenied }
    }
    // A later status read can still say undetermined after iOS has already allowed notifications.
    if (result.permission === 'granted') return { ...next, permission: 'granted', reason: '' }
    return next
}

/** Registers with APNs or FCM. Refuses until permission is already granted. */
export async function registerExpoNativeDevice(
    native: ExpoNativeHost | undefined = expoNativeHost(),
    config: ExpoNativeConfig = expoNativeConfig(),
): Promise<ExpoNativeDeviceToken> {
    requireConfigured(config)
    const status = await readExpoNativeStatus(native, config)
    if (!status.available || !native) throw new Error(status.reason || expoNativeUnavailable)
    if (status.permission === 'undetermined') throw new Error(expoNativePermissionNeeded)
    if (status.permission !== 'granted') throw new Error(expoNativeDenied)
    const registered = await native.registerRemote()
    const data = registered.deviceToken?.trim() ?? ''
    if (!data) throw new Error(expoNativeRegisterFailed)
    const type = registered.type === 'android' ? 'android' : 'ios'
    return {
        type,
        data,
        applicationId: registered.applicationId || status.applicationId,
        deviceId: (registered.deviceId || status.deviceId).toLowerCase(),
        development: registered.development ?? status.development,
    }
}

function tokenFromExpoResponse(body: unknown): string {
    if (!body || typeof body !== 'object') throw new Error(expoNativeRegisterFailed)
    const data = (body as { data?: { expoPushToken?: unknown } }).data
    const token = data && typeof data === 'object' ? data.expoPushToken : undefined
    if (typeof token !== 'string' || !expoPushTokenValid(token)) throw new Error(expoNativeRegisterFailed)
    return token
}

/** Exchanges a device token for an Expo push token on the documented public endpoint. */
export async function exchangeExpoPushToken(
    device: ExpoNativeDeviceToken,
    config: ExpoNativeConfig = expoNativeConfig(),
    send: ExpoNativeFetch = defaultExpoFetch,
): Promise<ExpoPushToken> {
    requireConfigured(config)
    if (!device.data || !device.applicationId || !device.deviceId) throw new Error(expoNativeRegisterFailed)
    const response = await send(expoPushTokenUrl, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
            type: device.type === 'android' ? 'fcm' : 'apns',
            deviceId: device.deviceId.toLowerCase(),
            development: device.development,
            appId: device.applicationId,
            deviceToken: device.data,
            projectId: config.projectId,
        }),
    })
    if (!response.ok) throw new Error(expoNativeRegisterFailed)
    return { type: 'expo', data: tokenFromExpoResponse(await response.json()) }
}

async function defaultExpoFetch(
    url: string,
    init: { method: string; headers: Record<string, string>; body: string },
) {
    if (url !== expoPushTokenUrl) throw new Error(expoNativeRegisterFailed)
    const fetchFn = (globalThis as { fetch?: typeof fetch }).fetch
    if (typeof fetchFn !== 'function') throw new Error(expoNativeUnavailable)
    return fetchFn(url, init)
}

/**
 * Full host registration after an explicit permission grant.
 * Does not prompt. Stays disabled when the project id is missing.
 */
export async function registerExpoNative(
    native: ExpoNativeHost | undefined = expoNativeHost(),
    config: ExpoNativeConfig = expoNativeConfig(),
    send: ExpoNativeFetch = defaultExpoFetch,
): Promise<ExpoPushToken> {
    const device = await registerExpoNativeDevice(native, config)
    return exchangeExpoPushToken(device, config, send)
}
