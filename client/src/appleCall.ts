import { appleFetch } from './appleFetch.ts'
import { appleCallConnect } from './appleCallSocket.ts'
import { bindAppleMediaNative, createAppleCallPorts, type AppleCallPorts, type AppleMediaNative } from './call/applePorts.ts'
import { createLiveCall, type LiveCall } from './call/lifecycle.ts'
import type { CallConnect, ProbeFetch } from './call/ports.ts'
import { holdSpeakerForCall } from './nativeSpeechPlayback.ts'
import type { Session } from './session.ts'
import { createSessionCallScope, type SessionCallScope } from './sessionCall.ts'

const clockMs = 250

export type AppleCallClock = {
    every(milliseconds: number, tick: (elapsed: number) => void): () => void
}

export type AppleCallCapabilities = {
    /**
     * True only when the conversation capabilities response said `videoAvailable: true`.
     * That literal also means the bot has a configured live face. Anything else stays voice-only.
     */
    liveFace?: boolean
    /**
     * True only when the same capabilities response authorized a face.
     * Unknown or omitted stays off, matching the hosted preset.
     */
    policyAllowsAvatar?: boolean
}

export type AppleCallOptions = {
    session: Session
    threadId: string
    media: AppleMediaNative
    capabilities?: AppleCallCapabilities
    askVideo?: boolean
    fetch?: ProbeFetch
    connect?: CallConnect
    clock?: AppleCallClock
    requestPermission?: boolean
}

export type AppleCallView = ReturnType<LiveCall['view']> & {
    face: 'still' | 'live' | 'stalled'
}

export type AppleCall = {
    readonly whenProbed: Promise<void>
    start(): Promise<void>
    view(): AppleCallView
    mute(muted: boolean): void
    setVideo(on: boolean): void
    hangup(): void
    close(): void
}

/**
 * One Apple live call. The screen reads `view()` and sends mute, video, hangup,
 * and close. Probe, socket, microphone, playback, and the face stay here.
 */
export async function createAppleCall(options: AppleCallOptions): Promise<AppleCall> {
    const liveFace = options.capabilities?.liveFace === true
    const policyAllowsAvatar = options.capabilities?.policyAllowsAvatar === true
    let ports: AppleCallPorts | null = null
    let scope: SessionCallScope | null = null
    let call: LiveCall | null = null
    let stopClock: (() => void) | null = null
    let closed = false
    let releaseSpeaker: (() => void) | null = null

    // Once only: a second close could reach speech playback that started after this call.
    const closePorts = () => {
        if (!ports) return
        ports.close()
        ports = null
        releaseSpeaker?.()
    }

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
        closePorts()
        scope?.release()
        scope = null
        call = null
    }

    try {
        scope = createSessionCallScope(options.session, {
            threadId: options.threadId,
            head: 'apple',
            end: () => release(),
        })
        // Stops speech playback first: this call owns the audio engine until its ports close.
        releaseSpeaker = await holdSpeakerForCall()
        if (closed) throw new Error('The session changed. Try again.')
        ports = await createAppleCallPorts(options.media, {
            offersVideo: liveFace,
            policyAllowsAvatar,
            requestPermission: options.requestPermission,
        })
        // Reset can release the scope before the permission prompt returns.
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
            fetch: options.fetch ?? appleCallFetch(),
            connect: options.connect ?? appleCallConnect,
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
                    if (!closed) live.advance(elapsed)
                })
                try {
                    await live.start()
                } finally {
                    const phase = live.view().phase
                    if (phase === 'ended' || phase === 'not-started' || phase === 'idle') {
                        stopClock?.()
                        stopClock = null
                        closePorts()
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
        releaseSpeaker?.()
        throw error
    }
}

/** Binds a React Native media module without importing React Native in this file. */
export function appleCallMedia(module: Parameters<typeof bindAppleMediaNative>[0], emitter?: Parameters<typeof bindAppleMediaNative>[1]) {
    return bindAppleMediaNative(module, emitter)
}

/** Probe and capabilities GET for the Apple host. Uses `appleFetch` and never puts a token on the URL. */
export function appleCallFetch(): ProbeFetch {
    return async (url, init) => {
        const response = await appleFetch(url, {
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

function defaultClock(): AppleCallClock {
    return {
        every(milliseconds, tick) {
            const timer = setInterval(() => tick(milliseconds), milliseconds)
            return () => clearInterval(timer)
        },
    }
}
