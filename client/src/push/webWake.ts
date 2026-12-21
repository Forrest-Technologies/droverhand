import { isUuid } from '../chatCards.ts'

export const webPushKinds = [
    'run.finished',
    'run.failed',
    'approval.waiting',
    'secret_input.waiting',
    'outreach.message',
    'device.test',
] as const

export type WebPushKind = (typeof webPushKinds)[number]

export type WebPushWake = {
    kind: WebPushKind
    thread: string
    user: string
}

export type WebWakeDecision =
    | { refreshInbox: true; wake: WebPushWake }
    | { refreshInbox: false }

const ignored: WebWakeDecision = { refreshInbox: false }

const kinds = new Set<string>(webPushKinds)

/**
 * Push payloads are untrusted. Only `{ kind, thread, user }` with known kinds
 * and UUID identifiers may wake the signed-in person. URLs and other targets
 * are ignored.
 */
export function readWebWake(data: unknown, signedIn: boolean): WebWakeDecision {
    if (!signedIn) return ignored
    const payload = payloadOf(data)
    if (!payload) return ignored
    if (typeof payload.kind !== 'string' || !kinds.has(payload.kind)) return ignored
    if (typeof payload.thread !== 'string' || !isUuid(payload.thread)) return ignored
    if (typeof payload.user !== 'string' || !isUuid(payload.user)) return ignored
    return {
        refreshInbox: true,
        wake: { kind: payload.kind as WebPushKind, thread: payload.thread, user: payload.user },
    }
}

export function chatPath(threadId: string): string | null {
    if (!isUuid(threadId)) return null
    return `/chats/${threadId}`
}

export function sameOriginChatUrl(origin: string, threadId: string): string | null {
    const path = chatPath(threadId)
    if (!path) return null
    try {
        const url = new URL(path, origin)
        if (url.origin !== origin || url.pathname !== path || url.search || url.hash) return null
        return url.href
    } catch {
        return null
    }
}

function payloadOf(data: unknown): Record<string, unknown> | null {
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null
    const record = data as Record<string, unknown>
    if (record.data && typeof record.data === 'object' && !Array.isArray(record.data) && record.kind === undefined) {
        return record.data as Record<string, unknown>
    }
    return record
}
