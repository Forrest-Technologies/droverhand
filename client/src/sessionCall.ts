import type { CallHead, CallScope } from './call/ports.ts'
import { sameCallScope } from './call/probe.ts'
import type { Session } from './session.ts'
import { readSessionScope } from './sessionScope.ts'

export type SessionCallInput = {
    threadId: string
    head: CallHead
    /** Called when the session resets so the host can close the live call. */
    end?: () => void
}

export type SessionCallScope = CallScope & {
    /** Drops the reset listener. Safe to call more than once. */
    release(): void
}

/**
 * Builds a CallScope from the signed-in session. The bearer is read at probe
 * time and is never copied onto a screen, a URL, or a log line.
 */
export function createSessionCallScope(session: Session, input: SessionCallInput): SessionCallScope {
    const captured = readSessionScope(session)
    if (!captured) throw new Error('Choose an account and a space first.')
    if (!input.threadId.trim()) throw new Error('Choose a conversation first.')
    const threadId = input.threadId
    const snapshot = {
        origin: captured.origin,
        spaceId: captured.spaceId,
        threadId,
        accountId: captured.userId,
        generation: captured.generation,
    }
    let live = true
    const stop = session.onReset(() => {
        live = false
        input.end?.()
    })

    function current() {
        return live && sameCallScope(session, snapshot, threadId)
    }

    function release() {
        live = false
        stop()
    }

    return {
        origin: captured.origin,
        accountId: captured.userId,
        spaceId: captured.spaceId,
        threadId,
        mode: session.mode,
        head: input.head,
        async bearer() {
            if (!current()) return null
            const auth = await session.authorize(captured, 'GET')
            if (!current()) return null
            return auth?.bearer ?? null
        },
        cookie() {
            if (!current()) return null
            return session.cookie(captured.origin)
        },
        current,
        release,
    }
}
