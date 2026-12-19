import { createAppleCall, type AppleCall, type AppleCallClock, type AppleCallView } from './appleCall.ts'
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

export type AppleCallHost = {
    media: AppleMediaNative
    /** False when `DroverMedia` is missing. Status stays unavailable and nothing prompts. */
    available?: boolean
    fetch?: ProbeFetch
    connect?: CallConnect
    clock?: AppleCallClock
}

type ActiveCall = {
    thread: string
    generation: number
    call: AppleCall
}

/**
 * One Apple call for the signed-in session. The screen polls `status` and
 * starts a call only through `start`. Live faces stay off: the policy routes
 * that report `AllowLiveAvatars` are admin-only, so this host cannot confirm
 * them for a conversation.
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
    let epoch = 0

    const closeActive = () => {
        const current = active
        active = null
        current?.call.close()
    }

    session.onReset(() => {
        epoch += 1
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
        return {
            available: true,
            videoAvailable: false,
            view: viewFor(thread),
        }
    }

    function owns(thread: string): boolean {
        return Boolean(active && active.thread === thread && active.generation === session.generation)
    }

    async function start(thread: string, video: boolean): Promise<CallStatus> {
        void video
        if (!live()) return unavailableCallStatus
        if (!thread.trim()) throw new Error('Choose a conversation first.')
        // Never queue a second start across a permission prompt or account change.
        if (opening) throw new Error('A call is already starting.')
        if (owns(thread) && active) return snapshot(thread)
        if (active && active.thread !== thread) closeActive()
        const started = ++epoch
        const generation = session.generation
        let created: AppleCall | null = null
        opening = thread
        try {
            created = await createAppleCall({
                session,
                threadId: thread,
                media: host.media,
                capabilities: { liveFace: false, policyAllowsAvatar: false },
                askVideo: false,
                fetch: host.fetch,
                connect: host.connect,
                clock: host.clock,
                requestPermission: true,
            })
            if (started !== epoch || session.generation !== generation) {
                created.close()
                throw new Error('The session changed. Try again.')
            }
            active = { thread, generation, call: created }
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
            void on
            return snapshot(thread)
        },
        end(thread) {
            if (opening === thread) epoch += 1
            if (owns(thread)) closeActive()
            return snapshot(thread)
        },
        close() {
            epoch += 1
            closeActive()
        },
    }
}

function screenView(view: AppleCallView): AppleCallView {
    return { ...view, outbound: [] }
}
