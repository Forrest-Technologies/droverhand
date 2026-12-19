const expoToken = /^(?:ExponentPushToken|ExpoPushToken)\[[A-Za-z0-9_-]{8,200}\]$/
const installationId = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

/** True when the value is an Expo push token. The token itself is never copied into an error. */
export function isExpoPushToken(value: unknown): value is string {
    return typeof value === 'string' && expoToken.test(value)
}

/** True when the value is a UUID installation id. */
export function isInstallationId(value: unknown): value is string {
    return typeof value === 'string' && installationId.test(value)
}

export function readExpoPushToken(value: unknown): string {
    if (!isExpoPushToken(value)) throw new Error('This device did not give a usable notification token.')
    return value
}

export function readInstallationId(value: unknown): string {
    if (!isInstallationId(value)) throw new Error('This device did not give a usable installation id.')
    return value
}
