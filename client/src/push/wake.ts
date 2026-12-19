export type ExpoWakeDecision =
    | { refreshInbox: true }
    | { refreshInbox: false }

const ignored: ExpoWakeDecision = { refreshInbox: false }
const wake: ExpoWakeDecision = { refreshInbox: true }

/**
 * Notification data is untrusted. Only `{ kind: 'wake' }` may ask the host to
 * refresh the inbox, and only while a person is signed in. Target URLs, thread
 * ids, and every other field are ignored.
 */
export function readExpoWake(data: unknown, signedIn: boolean): ExpoWakeDecision {
    if (!signedIn) return ignored
    const payload = payloadOf(data)
    if (!payload) return ignored
    if (payload.kind !== 'wake') return ignored
    return wake
}

function payloadOf(data: unknown): Record<string, unknown> | null {
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null
    const record = data as Record<string, unknown>
    if (record.data && typeof record.data === 'object' && !Array.isArray(record.data) && record.kind === undefined) {
        return record.data as Record<string, unknown>
    }
    return record
}
