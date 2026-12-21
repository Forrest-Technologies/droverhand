import {
    createAndroidCall,
    type AndroidCall,
    type AndroidCallClock,
    type AndroidCallView,
} from './androidCall.ts'
import type { AndroidVoiceNative } from './call/androidPorts.ts'
import { readCallVideoAvailable } from './call/capabilities.ts'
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

export type AndroidCallHost = {
    voice: AndroidVoiceNative
    /** False when `DroverVoice` or `DroverSocket` is missing. Status stays unavailable and nothing prompts. */
    available?: boolean
    fetch: ProbeFetch
    connect: CallConnect
    clock?: AndroidCallClock
    /** Bound for the capabilities GET. A timeout still lets the audio call proceed. */
    capabilitiesTimeoutMs?: number
}

type ActiveCall = {
    thread: string
    generation: number
    call: AndroidCall
    videoAvailable: boolean
}

/**
 * One Android live voice call for the signed-in session.
 * `status` never starts a call, never asks for microphone permission, and never fetches capabilities.
 * Explicit `start` runs the scoped capabilities check, asks for microphone permission only after start,
 * Video is offered only after `start` reads a literal `videoAvailable: true`
 * and the native `DroverLiveAvatar` decoder is present.
 */
export function createAndroidCallHost(host: AndroidCallHost): CallHostFactory {
    return {
        create(session) {
            if (host.available === false) return unavailableCallRuntime()
            return createAndroidCallRuntime(session, host)
        },
    }
}

export function createAndroidCallRuntime(session: Session, host: AndroidCallHost): CallRuntime {
    let active: ActiveCall | null = null
    let opening: string | null = null
    let openingAbort: AbortController | null = null
    let epoch = 0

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

    function viewFor(thread: string): AndroidCallView | null {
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
        // Never queue a second start across capabilities, permission, or an account/space change.
        if (opening) throw new Error('A call is already starting.')
        if (owns(thread) && active) return snapshot(thread)
        if (active && active.thread !== thread) closeActive()
        const started = ++epoch
        const generation = session.generation
        const abort = new AbortController()
        let created: AndroidCall | null = null
        let scope: ReturnType<typeof createSessionCallScope> | null = null
        opening = thread
        openingAbort = abort
        try {
            scope = createSessionCallScope(session, { threadId: thread, head: 'android' })
            const capabilities = await readCallVideoAvailable(scope, host.fetch, {
                signal: abort.signal,
                timeoutMs: host.capabilitiesTimeoutMs,
            })
            if (
                started !== epoch ||
                session.generation !== generation ||
                capabilities.kind !== 'ready' ||
                !scope.current()
            ) {
                throw new Error(
                    abort.signal.aborted || started !== epoch
                        ? 'The call was cancelled.'
                        : 'The session changed. Try again.',
                )
            }
            const videoAvailable = capabilities.videoAvailable === true && typeof host.voice.showLive === 'function'
            created = await createAndroidCall({
                session,
                threadId: thread,
                voice: host.voice,
                capabilities: { liveFace: videoAvailable, policyAllowsAvatar: videoAvailable },
                askVideo: video === true && videoAvailable,
                fetch: host.fetch,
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

function screenView(view: AndroidCallView): AndroidCallView {
    return { ...view, outbound: [] }
}
