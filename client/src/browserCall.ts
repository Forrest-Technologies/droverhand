import { createBrowserCallConnect } from './browserCallSocket.ts'
import { createBrowserCallPorts, type BrowserAudioHost, type BrowserCallPorts } from './call/browserAudio.ts'
import { createLiveCall, type LiveCall } from './call/lifecycle.ts'
import type { CallConnect, ProbeFetch } from './call/ports.ts'
import type { BrowserWebSocketConstructor } from './call/socket.ts'
import type { FetchLike } from './http.ts'
import { parseOrigin } from './origin.ts'
import type { Session } from './session.ts'
import { createSessionCallScope, type SessionCallScope } from './sessionCall.ts'

const clockMs = 250

export type BrowserCallClock = {
    every(milliseconds: number, tick: (elapsed: number) => void): () => void
}

export type BrowserCallOptions = {
    session: Session
    pageOrigin: string
    threadId: string
    audio?: BrowserAudioHost
    fetch: ProbeFetch
    connect?: CallConnect
    webSocket?: BrowserWebSocketConstructor
    clock?: BrowserCallClock
    signal?: AbortSignal
}

export type BrowserCallView = ReturnType<LiveCall['view']> & {
    face: 'still' | 'live' | 'stalled'
}

export type BrowserCall = {
    readonly whenProbed: Promise<void>
    start(): Promise<void>
    view(): BrowserCallView
    mute(muted: boolean): void
    hangup(): void
    close(): void
}

/**
 * One browser live voice call. Probe, same-origin socket, and Web Audio capture/playback
 * stay behind the shared call session. The browser host stays voice-only with no avatar promise.
 */
export function createBrowserCall(options: BrowserCallOptions): BrowserCall {
    if (options.session.mode !== 'browser') throw new Error('A browser call requires a browser session.')
    const pageOrigin = parseOrigin(options.pageOrigin)
    let ports: BrowserCallPorts | null = null
    let scope: SessionCallScope | null = null
    let call: LiveCall | null = null
    let stopClock: (() => void) | null = null
    let closed = false

    const stopTicker = () => {
        stopClock?.()
        stopClock = null
    }

    const release = () => {
        if (closed) return
        closed = true
        stopTicker()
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
            head: 'browser',
            end: () => release(),
        })
        if (scope.origin !== pageOrigin) {
            throw new Error('The browser stays on this server.')
        }
        ports = createBrowserCallPorts(options.audio)
        const connect =
            options.connect ??
            createBrowserCallConnect({
                pageOrigin,
                webSocket: options.webSocket,
            })
        const live = createLiveCall({
            scope,
            askVideo: false,
            fetch: options.fetch,
            connect,
            microphone: ports.microphone,
            speaker: ports.speaker,
            avatar: ports.avatar,
            signal: options.signal,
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
                    if (closed) return
                    const phase = live.view().phase
                    if (phase === 'ended' || phase === 'not-started' || phase === 'idle') {
                        stopTicker()
                        return
                    }
                    live.advance(elapsed)
                })
                try {
                    await live.start()
                } finally {
                    const phase = live.view().phase
                    if (phase === 'ended' || phase === 'not-started' || phase === 'idle') {
                        stopTicker()
                        ports?.close()
                    }
                }
            },
            view() {
                return { ...live.view(), face: 'still' }
            },
            mute(muted: boolean) {
                if (!closed) live.mute(muted)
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

/** Probe and capabilities GET for the browser host. Uses same-origin cookies and sends no bearer. */
export function browserCallFetch(fetchImpl: FetchLike): ProbeFetch {
    return async (url, init) => {
        const response = await fetchImpl(url, {
            method: init.method,
            headers: init.headers,
            redirect: 'manual',
            credentials: 'include',
            signal: init.signal ?? new AbortController().signal,
        })
        return {
            status: response.status,
            headers: response.headers,
            text: () => response.text(),
        }
    }
}

function defaultClock(): BrowserCallClock {
    return {
        every(milliseconds, tick) {
            const timer = setInterval(() => tick(milliseconds), milliseconds) as ReturnType<typeof setInterval> & {
                unref?: () => void
            }
            timer.unref?.()
            return () => clearInterval(timer)
        },
    }
}
