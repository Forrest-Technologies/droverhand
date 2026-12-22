/** Documented Expo push-token exchange. Do not point this at another host. */
export const expoPushTokenUrl = 'https://exp.host/--/api/v2/push/getExpoPushToken'

export const expoNativeUnconfigured = 'Expo push is not configured on this build.'
export const expoNativeUnavailable = 'Push is not available on this development host.'
export const expoNativePermissionNeeded = 'Allow notifications before registering this device.'
export const expoNativeDenied = 'Notifications are off for DroverHand.'
export const expoExchangeFailed = 'Expo did not issue a notification token.'
export const expoExchangeUnreachable = 'Could not reach Expo for notifications.'
export const expoNativeRegisterFailed = 'This device could not register for notifications.'

export type ExpoNativePermission = 'undetermined' | 'denied' | 'granted' | 'unavailable'

export type ExpoNativeConfig = {
    projectId?: string
}

export type ExpoNativeStatus = {
    configured: boolean
    available: boolean
    permission: ExpoNativePermission
    applicationId: string
    deviceId: string
    development: boolean
    apsEnvironment: string
    reason: string
}

export type ExpoNativeDeviceToken = {
    type: 'ios' | 'android'
    data: string
    applicationId: string
    deviceId: string
    development: boolean
}

export type ExpoPushToken = {
    type: 'expo'
    data: string
}

export type ExpoNativeHost = {
    createInstallationId?(): Promise<string>
    openNotificationSettings?(): Promise<void>
    status(): Promise<{
        available?: boolean
        permission?: string
        applicationId?: string
        deviceId?: string
        development?: boolean
        apsEnvironment?: string
        deviceToken?: string
        reason?: string
    }>
    requestPermission(): Promise<{
        permission?: string
        granted?: boolean
    }>
    registerRemote(): Promise<{
        type?: string
        deviceToken?: string
        applicationId?: string
        deviceId?: string
        development?: boolean
    }>
}

export type ExpoNativeFetch = (
    url: string,
    init: { method: string; headers: Record<string, string>; body: string },
) => Promise<{ ok: boolean; status: number; json(): Promise<unknown> }>

const projectIdPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const expoTokenPattern = /^(ExponentPushToken|ExpoPushToken)\[[A-Za-z0-9_-]+\]$/

let boundNative: ExpoNativeHost | null | undefined
let boundConfig: ExpoNativeConfig = {}

export function bindExpoNative(native: ExpoNativeHost | null | undefined, config: ExpoNativeConfig = {}) {
    boundNative = native ?? null
    boundConfig = { projectId: config.projectId?.trim() ?? '' }
}

export function expoNativeConfig(): ExpoNativeConfig {
    return { projectId: boundConfig.projectId ?? '' }
}

export function expoNativeHost(): ExpoNativeHost | undefined {
    if (boundNative !== undefined) return boundNative ?? undefined
    const host = globalThis as {
        nativeModuleProxy?: { DroverPush?: ExpoNativeHost }
        __turboModuleProxy?: (name: string) => ExpoNativeHost | null
    }
    const proxy = host.nativeModuleProxy?.DroverPush
    if (typeof proxy?.status === 'function' && typeof proxy.requestPermission === 'function' && typeof proxy.registerRemote === 'function') {
        return proxy
    }
    const turbo = host.__turboModuleProxy?.('DroverPush')
    if (typeof turbo?.status === 'function' && typeof turbo.requestPermission === 'function' && typeof turbo.registerRemote === 'function') {
        return turbo
    }
    return undefined
}

export function expoProjectIdValid(projectId: string | undefined): boolean {
    return typeof projectId === 'string' && projectIdPattern.test(projectId.trim())
}

export function expoPushTokenValid(token: string | undefined): boolean {
    return typeof token === 'string' && expoTokenPattern.test(token)
}

export function expoNativeConfigured(config: ExpoNativeConfig = expoNativeConfig()): boolean {
    return expoProjectIdValid(config.projectId)
}

function permissionOf(value: string | undefined): ExpoNativePermission {
    if (value === 'granted' || value === 'denied' || value === 'undetermined' || value === 'unavailable') return value
    return 'unavailable'
}

export async function readExpoNativeStatus(
    native: ExpoNativeHost | undefined = expoNativeHost(),
    config: ExpoNativeConfig = expoNativeConfig(),
): Promise<ExpoNativeStatus> {
    const configured = expoNativeConfigured(config)
    if (!configured) {
        return {
            configured: false,
            available: false,
            permission: 'unavailable',
            applicationId: '',
            deviceId: '',
            development: true,
            apsEnvironment: '',
            reason: expoNativeUnconfigured,
        }
    }
    if (!native) {
        return {
            configured: true,
            available: false,
            permission: 'unavailable',
            applicationId: '',
            deviceId: '',
            development: true,
            apsEnvironment: '',
            reason: expoNativeUnavailable,
        }
    }
    const raw = await native.status()
    const available = raw.available === true
    return {
        configured: true,
        available,
        permission: available ? permissionOf(raw.permission) : 'unavailable',
        applicationId: raw.applicationId ?? '',
        deviceId: (raw.deviceId ?? '').toLowerCase(),
        development: raw.development !== false,
        apsEnvironment: raw.apsEnvironment ?? '',
        reason: available ? '' : raw.reason || expoNativeUnavailable,
    }
}
