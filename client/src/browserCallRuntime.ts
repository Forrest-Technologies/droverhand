import {
    browserCallFetch,
    createBrowserCall,
    type BrowserCall,
    type BrowserCallClock,
    type BrowserCallView,
} from './browserCall.ts'
import { browserSocketAvailable, createBrowserCallConnect } from './browserCallSocket.ts'
import { createBrowserFetch } from './browserFetch.ts'
import { browserAudioAvailable, type BrowserAudioHost } from './call/browserAudio.ts'
import { readCallVideoAvailable } from './call/capabilities.ts'
import type { CallConnect, ProbeFetch } from './call/ports.ts'
import type { BrowserWebSocketConstructor } from './call/socket.ts'
import {
    unavailableCallRuntime,
    unavailableCallStatus,
    type CallHostFactory,
    type CallRuntime,
    type CallStatus,
} from './callHandlers.ts'
import { parseOrigin } from './origin.ts'
import type { Session } from './session.ts'
import { createSessionCallScope } from './sessionCall.ts'

export type PageLifecycleTarget = {
    addEventListener(type: 'pagehide', listener: () => void): void
    removeEventListener(type: 'pagehide', listener: () => void): void
}

export type BrowserCallHost = {
    pageOrigin: string
    /** Override browser capability detection. False keeps status unavailable and never prompts. */
    available?: boolean
    fetch?: ProbeFetch
    connect?: CallConnect
    webSocket?: BrowserWebSocketConstructor
    audio?: BrowserAudioHost
    clock?: BrowserCallClock
    /** Bound for the capabilities GET. A timeout leaves the call on audio. */
    capabilitiesTimeoutMs?: number
    pageEvents?: PageLifecycleTarget
}

type ActiveCall = {
    thread: string
    generation: number
    call: BrowserCall
    videoAvailable: boolean
}

/**
 * One browser live voice call for the signed-in session.
 * `callStatus` never prompts, never touches Web Audio, and never fetches capabilities or the probe.
 * Only explicit `startCall` reads same-origin capabilities and opens the call.
 * Video is offered only after `start` reads a literal `videoAvailable: true`.
 */
export function createBrowserCallHost(host: BrowserCallHost): CallHostFactory {
    const pageOrigin = parseOrigin(host.pageOrigin)
    return {
        create(session) {
            if (host.available === false) return unavailableCallRuntime()
            return createBrowserCallRuntime(session, { ...host, pageOrigin })
        },
    }
}

export function createBrowserCallRuntime(session: Session, host: BrowserCallHost): CallRuntime {
    const pageOrigin = parseOrigin(host.pageOrigin)
    let active: ActiveCall | null = null
    let opening: string | null = null
    let openingAbort: AbortController | null = null
    let stopPageHide: (() => void) | null = null
    let epoch = 0
    const fetchImpl = host.fetch ?? browserCallFetch(createBrowserFetch({ pageOrigin }))
    const connect = host.connect ?? createBrowserCallConnect({ pageOrigin, webSocket: host.webSocket })

    const detachPageHide = () => {
        stopPageHide?.()
        stopPageHide = null
    }

    const closeActive = () => {
        detachPageHide()
        const current = active
        active = null
        current?.call.close()
    }

    const cancelOpening = () => {
        epoch += 1
        openingAbort?.abort()
    }

    const attachPageHide = () => {
        detachPageHide()
        const target = host.pageEvents ?? defaultPageEvents()
        if (!target) return
        const onPageHide = () => {
            cancelOpening()
            closeActive()
        }
        target.addEventListener('pagehide', onPageHide)
        stopPageHide = () => target.removeEventListener('pagehide', onPageHide)
    }

    session.onReset(() => {
        cancelOpening()
        closeActive()
    })

    function live(): boolean {
        if (host.available === false) return false
        if (host.available === true) return true
        return browserAudioAvailable(host.audio) && Boolean(host.connect || browserSocketAvailable(host.webSocket))
    }

    function viewFor(thread: string): BrowserCallView | null {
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
        if (opening) throw new Error('A call is already starting.')
        if (owns(thread) && active) return snapshot(thread)
        if (active && active.thread !== thread) closeActive()
        const started = ++epoch
        const generation = session.generation
        const abort = new AbortController()
        let created: BrowserCall | null = null
        let scope: ReturnType<typeof createSessionCallScope> | null = null
        opening = thread
        openingAbort = abort
        try {
            scope = createSessionCallScope(session, { threadId: thread, head: 'browser' })
            if (scope.mode !== 'browser' || scope.origin !== pageOrigin) {
                throw new Error('The browser stays on this server.')
            }
            attachPageHide()
            const capabilities = await readCallVideoAvailable(scope, fetchImpl, {
                signal: abort.signal,
                timeoutMs: host.capabilitiesTimeoutMs,
            })
            if (started !== epoch || session.generation !== generation || capabilities.kind !== 'ready' || !scope.current()) {
                throw new Error(
                    abort.signal.aborted || started !== epoch
                        ? 'The call was cancelled.'
                        : 'The session changed. Try again.',
                )
            }
            const videoAvailable = capabilities.videoAvailable === true
            created = createBrowserCall({
                session,
                pageOrigin,
                threadId: thread,
                audio: host.audio,
                capabilities: { liveFace: videoAvailable, policyAllowsAvatar: videoAvailable },
                askVideo: video === true && videoAvailable,
                fetch: fetchImpl,
                connect,
                webSocket: host.webSocket,
                clock: host.clock,
                signal: abort.signal,
            })
            if (started !== epoch || session.generation !== generation) {
                created.close()
                throw new Error(
                    abort.signal.aborted || started !== epoch
                        ? 'The call was cancelled.'
                        : 'The session changed. Try again.',
                )
            }
            active = { thread, generation, call: created, videoAvailable }
            await created.start()
            if (started !== epoch || session.generation !== generation || active?.call !== created) {
                created.close()
                if (active?.call === created) {
                    active = null
                    detachPageHide()
                }
                throw new Error(
                    abort.signal.aborted || started !== epoch
                        ? 'The call was cancelled.'
                        : 'The session changed. Try again.',
                )
            }
        } catch (error) {
            created?.close()
            if (active?.call === created) {
                active = null
                detachPageHide()
            }
            throw error
        } finally {
            if (!active) detachPageHide()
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

function screenView(view: BrowserCallView): BrowserCallView {
    return { ...view, outbound: [] }
}

function defaultPageEvents(): PageLifecycleTarget | undefined {
    const target = globalThis as {
        addEventListener?: (type: string, listener: () => void) => void
        removeEventListener?: (type: string, listener: () => void) => void
    }
    if (typeof target.addEventListener !== 'function' || typeof target.removeEventListener !== 'function') {
        return undefined
    }
    return {
        addEventListener(type, listener) {
            target.addEventListener?.(type, listener)
        },
        removeEventListener(type, listener) {
            target.removeEventListener?.(type, listener)
        },
    }
}
