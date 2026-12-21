import {
    bindAndroidVoiceNative,
    createAndroidCallPorts,
    type AndroidCallPorts,
    type AndroidVoiceNative,
} from './call/androidPorts.ts'
import { createLiveCall, type LiveCall } from './call/lifecycle.ts'
import type { CallConnect, ProbeFetch } from './call/ports.ts'
import type { FetchLike } from './http.ts'
import type { Session } from './session.ts'
import { createSessionCallScope, type SessionCallScope } from './sessionCall.ts'

const clockMs = 250

export type AndroidCallClock = {
    every(milliseconds: number, tick: (elapsed: number) => void): () => void
}

export type AndroidCallCapabilities = {
    liveFace?: boolean
    policyAllowsAvatar?: boolean
}

export type AndroidCallOptions = {
    session: Session
    threadId: string
    voice: AndroidVoiceNative
    capabilities?: AndroidCallCapabilities
    askVideo?: boolean
    fetch: ProbeFetch
    connect: CallConnect
    clock?: AndroidCallClock
    requestPermission?: boolean
}

export type AndroidCallView = ReturnType<LiveCall['view']> & {
    face: 'still' | 'live' | 'stalled'
}

export type AndroidCall = {
    readonly whenProbed: Promise<void>
    start(): Promise<void>
    view(): AndroidCallView
    mute(muted: boolean): void
    setVideo(on: boolean): void
    hangup(): void
    close(): void
}

/**
 * One Android live voice call. Drives the shared call session with Android's
 * microphone and playback ports, authenticated probe, and scoped WebSocket.
 * Live faces stay off unless capabilities authorize them and the native decoder is present.
 */
export async function createAndroidCall(options: AndroidCallOptions): Promise<AndroidCall> {
    const liveFace = options.capabilities?.liveFace === true
    const policyAllowsAvatar = options.capabilities?.policyAllowsAvatar === true
    let ports: AndroidCallPorts | null = null
    let scope: SessionCallScope | null = null
    let call: LiveCall | null = null
    let stopClock: (() => void) | null = null
    let closed = false

    const release = () => {
        if (closed) return
        closed = true
        stopClock?.()
        stopClock = null
        try {
            call?.close()
        } catch {
            // Ports still close below.
        }
        ports?.close()
        ports = null
        scope?.release()
        scope = null
        call = null
    }

    try {
        scope = createSessionCallScope(options.session, {
            threadId: options.threadId,
            head: 'android',
            end: () => release(),
        })
        ports = await createAndroidCallPorts(options.voice, {
            requestPermission: options.requestPermission === true,
            offersVideo: liveFace,
            policyAllowsAvatar,
        })
        // Reset or hangup can release the scope while the Android permission dialog is open.
        if (closed) {
            ports.close()
            throw new Error('The session changed. Try again.')
        }
        if (!scope.current()) {
            release()
            throw new Error('This request belongs to another space.')
        }
        const live = createLiveCall({
            scope,
            askVideo: options.askVideo === true && liveFace && policyAllowsAvatar,
            fetch: options.fetch,
            connect: options.connect,
            microphone: ports.microphone,
            speaker: ports.speaker,
            avatar: ports.avatar,
        })
        call = live
        const clock = options.clock ?? defaultClock()
        return {
            get whenProbed() {
                return live.whenProbed
            },
            async start() {
                if (closed) return
                stopClock ??= clock.every(clockMs, (elapsed) => {
                    if (!closed) {
                        live.advance(elapsed)
                        ports?.avatar.tick()
                    }
                })
                try {
                    await live.start()
                } finally {
                    const phase = live.view().phase
                    if (phase === 'ended' || phase === 'not-started' || phase === 'idle') {
                        stopClock?.()
                        stopClock = null
                        ports?.close()
                    }
                }
            },
            view() {
                const seen = live.view()
                return { ...seen, face: ports?.avatar.face ?? seen.face }
            },
            mute(muted: boolean) {
                if (!closed) live.mute(muted)
            },
            setVideo(on: boolean) {
                if (!closed) live.setVideo(on)
            },
            hangup() {
                if (!closed) live.hangup()
            },
            close() {
                release()
            },
        }
    } catch (error) {
        release()
        throw error
    }
}

/** Binds a React Native `DroverVoice` module without importing React Native in this file. */
export function androidCallVoice(
    module: Parameters<typeof bindAndroidVoiceNative>[0],
    emitter?: Parameters<typeof bindAndroidVoiceNative>[1],
) {
    return bindAndroidVoiceNative(module, emitter)
}

/** Adapts the Android streaming fetch to the call probe and capabilities GET. */
export function createAndroidCallFetch(fetchImpl: FetchLike): ProbeFetch {
    return async (url, init) => {
        const response = await fetchImpl(url, {
            method: init.method,
            headers: init.headers,
            redirect: init.redirect,
            credentials: init.credentials,
            signal: init.signal ?? new AbortController().signal,
        })
        return {
            status: response.status,
            headers: response.headers,
            text: () => response.text(),
        }
    }
}

function defaultClock(): AndroidCallClock {
    return {
        every(milliseconds, tick) {
            const timer = setInterval(() => tick(milliseconds), milliseconds)
            return () => clearInterval(timer)
        },
    }
}
