import { appleCallFetch, createAppleCall, type AppleCall, type AppleCallClock, type AppleCallView } from './appleCall.ts'
import { readCallVideoAvailable } from './call/capabilities.ts'
import type { AppleMediaNative } from './call/applePorts.ts'
import type { CallConnect, ProbeFetch } from './call/ports.ts'
import {
    unavailableCallRuntime,
    unavailableCallStatus,
    type CallHostFactory,
    type CallRuntime,
    type CallStatus,
} from './callHandlers.ts'
import type { Session } from './session.ts'
import { createSessionCallScope } from './sessionCall.ts'

export type AppleCallHost = {
    media: AppleMediaNative
    /** False when `DroverMedia` is missing. Status stays unavailable and nothing prompts. */
    available?: boolean
    fetch?: ProbeFetch
    connect?: CallConnect
    clock?: AppleCallClock
    /** Bound for the capabilities GET. A timeout leaves the call on audio. */
    capabilitiesTimeoutMs?: number
}

type ActiveCall = {
    thread: string
    generation: number
    call: AppleCall
    videoAvailable: boolean
}

/**
 * One Apple call for the signed-in session. The screen polls `status` and
 * starts a call only through `start`. Video is offered only after `start`
 * reads a literal `videoAvailable: true` for that conversation.
 */
export function createAppleCallHost(host: AppleCallHost): CallHostFactory {
    return {
        create(session) {
            if (host.available === false) return unavailableCallRuntime()
            return createAppleCallRuntime(session, host)
        },
    }
}

export function createAppleCallRuntime(session: Session, host: AppleCallHost): CallRuntime {
    let active: ActiveCall | null = null
    let opening: string | null = null
    let openingAbort: AbortController | null = null
    let epoch = 0
    const fetchImpl = host.fetch ?? appleCallFetch()

    const closeActive = () => {
        const current = active
        active = null
        current?.call.close()
    }

    const cancelOpening = () => {
        epoch += 1
        openingAbort?.abort()
    }

    session.onReset(() => {
        cancelOpening()
        closeActive()
    })

    function live(): boolean {
        return host.available !== false
    }

    function viewFor(thread: string): AppleCallView | null {
        if (!active || active.thread !== thread) return null
        if (active.generation !== session.generation) return null
        return screenView(active.call.view())
    }

    function snapshot(thread: string): CallStatus {
        if (!live()) return unavailableCallStatus
        const current = active && active.thread === thread && active.generation === session.generation ? active : null
        return {
            available: true,
            videoAvailable: current?.videoAvailable === true,
            view: viewFor(thread),
        }
    }

    function owns(thread: string): boolean {
        return Boolean(active && active.thread === thread && active.generation === session.generation)
    }

    async function start(thread: string, video: boolean): Promise<CallStatus> {
        if (!live()) return unavailableCallStatus
        if (!thread.trim()) throw new Error('Choose a conversation first.')
        // Never queue a second start across a permission prompt or account change.
        if (opening) throw new Error('A call is already starting.')
        if (owns(thread) && active) return snapshot(thread)
        if (active && active.thread !== thread) closeActive()
        const started = ++epoch
        const generation = session.generation
        const abort = new AbortController()
        let created: AppleCall | null = null
        let scope: ReturnType<typeof createSessionCallScope> | null = null
        opening = thread
        openingAbort = abort
        try {
            scope = createSessionCallScope(session, { threadId: thread, head: 'apple' })
            const capabilities = await readCallVideoAvailable(scope, fetchImpl, {
                signal: abort.signal,
                timeoutMs: host.capabilitiesTimeoutMs,
            })
            if (started !== epoch || session.generation !== generation || capabilities.kind !== 'ready' || !scope.current()) {
                throw new Error(abort.signal.aborted || started !== epoch ? 'The call was cancelled.' : 'The session changed. Try again.')
            }
            const videoAvailable = capabilities.videoAvailable === true
            created = await createAppleCall({
                session,
                threadId: thread,
                media: host.media,
                capabilities: { liveFace: videoAvailable, policyAllowsAvatar: videoAvailable },
                askVideo: video === true && videoAvailable,
                fetch: fetchImpl,
                connect: host.connect,
                clock: host.clock,
                requestPermission: true,
            })
            if (started !== epoch || session.generation !== generation) {
                created.close()
                throw new Error('The session changed. Try again.')
            }
            active = { thread, generation, call: created, videoAvailable }
            await created.start()
            if (started !== epoch || session.generation !== generation || active?.call !== created) {
                created.close()
                if (active?.call === created) active = null
                throw new Error('The session changed. Try again.')
            }
        } catch (error) {
            created?.close()
            if (active?.call === created) active = null
            throw error
        } finally {
            scope?.release()
            if (openingAbort === abort) openingAbort = null
            opening = null
        }
        return snapshot(thread)
    }

    return {
        available: live,
        status: snapshot,
        start,
        mute(thread, muted) {
            if (owns(thread)) active?.call.mute(muted)
            return snapshot(thread)
        },
        video(thread, on) {
            if (owns(thread) && active?.videoAvailable) active.call.setVideo(on)
            return snapshot(thread)
        },
        end(thread) {
            if (opening === thread) cancelOpening()
            if (owns(thread)) closeActive()
            return snapshot(thread)
        },
        close() {
            cancelOpening()
            closeActive()
        },
    }
}

function screenView(view: AppleCallView): AppleCallView {
    return { ...view, outbound: [] }
}
