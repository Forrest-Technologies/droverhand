import { queueAudioOpen } from './audioHold.ts'
import { decodeText, limits } from './frames.ts'
import { parseOrigin } from '../origin.ts'
import type { AvatarPort, CallScope, ConnectedSocket, MicrophonePort, ProbeFetch, SpeakerPort } from './ports.ts'
import { callSocketUrl, probeCall } from './probe.ts'
import {
    abandonScope,
    acceptCapture,
    advance,
    createCallState,
    disconnect,
    hangup,
    notePlayed,
    noteProbe,
    noteSocketAccepted,
    noteSocketFailed,
    noteUnreachable,
    observe,
    receiveBinary,
    receiveText,
    setMuted,
    setVideo,
    stop,
    takeEffects,
} from './session.ts'

type Early = { kind: 'message'; data: string | Uint8Array } | { kind: 'close' }

export type LiveCallOptions = {
    scope: CallScope
    /** The person asked to see the bot's face. Reduced motion and policy can still keep the call on audio. */
    askVideo?: boolean
    fetch?: ProbeFetch
    connect: (url: string, scope: CallScope) => Promise<ConnectedSocket>
    microphone: MicrophonePort
    speaker: SpeakerPort
    avatar: AvatarPort
    signal?: AbortSignal
}

export type LiveCall = {
    /** Resolves once the probe has been classified, before the socket opens. */
    readonly whenProbed: Promise<void>
    start(): Promise<void>
    view(): ReturnType<typeof observe>
    mute(muted: boolean): void
    /** Host clock. Releases a held answer after one second and stalls a quiet face after four. */
    advance(milliseconds: number): void
    setVideo(on: boolean): void
    /** Asks the server to end the call. Cancelling while still connecting sends no hangup frame. */
    hangup(): void
    /** Releases the microphone, the loudspeaker, and the socket. An open call sends hangup first. */
    close(): void
}

export function createLiveCall(options: LiveCallOptions): LiveCall {
    const scope = options.scope
    const origin = parseOrigin(scope.origin)
    if (!scope.accountId.trim()) throw new Error('Sign in before continuing.')
    assertId(scope.spaceId, 'space')
    assertId(scope.threadId, 'thread')
    const fetchImpl = options.fetch ?? defaultFetch()
    const state = createCallState({
        spaceId: scope.spaceId,
        threadId: scope.threadId,
        reducedMotion: options.avatar.reducedMotion === true,
        offersVideo: options.avatar.offersVideo === true,
        policyAllowsAvatar: options.avatar.policyAllowsAvatar !== false,
        narrow: options.avatar.narrow === true,
        cancelsEcho: options.speaker.cancelsEcho !== false,
        capture: options.microphone.availability,
        head: scope.head,
        askVideo: options.askVideo === true,
    })
    const probed = gate()
    let socket: ConnectedSocket | null = null
    let stopped = false
    let busy = false
    let acceptMessages = false
    const early: Early[] = []
    const captures: Uint8Array[] = []
    let opening: Promise<void> | null = null

    function view() {
        const seen = observe(state)
        return {
            ...seen,
            upgrade: seen.upgrade ? { ...seen.upgrade } : null,
            audio: { ...seen.audio },
            outbound: seen.outbound.map((item) => ({ ...item })),
        }
    }

    function run(action: () => void) {
        if (stopped) return
        busy = true
        state.outbound = []
        const before = state.phase
        action()
        applyEffects()
        busy = false
        const finished =
            state.phase === 'ended' || state.phase === 'not-started' || (state.phase === 'idle' && before !== 'idle')
        if (finished) teardown()
        if (!busy && captures.length > 0) drainCaptures()
    }

    function applyEffects() {
        const effects = takeEffects(state)
        if (effects.flush) options.speaker.flush()
        for (const chunk of effects.play) options.speaker.enqueue(chunk)
        writeOutbound()
        if (effects.face?.kind === 'live' && effects.face.jpeg && effects.face.jpeg.byteLength > 0) {
            options.avatar.showLive(effects.face.jpeg, { answer: effects.face.answer, audioMs: effects.face.audioMs })
        } else if (effects.face?.kind === 'stalled') options.avatar.showStalled()
        else if (effects.face?.kind === 'still') options.avatar.showStill()
        if (state.microphone !== 'open') options.microphone.close()
        if (state.playback !== 'open') options.speaker.close()
    }

    function writeOutbound() {
        if (!socket) return
        for (const item of state.outbound) {
            if (item.kind === 'text') socket.send(item.json)
            else socket.send(item.pcm)
        }
    }

    function teardown() {
        if (stopped) return
        stopped = true
        options.microphone.close()
        options.speaker.close()
        socket?.close()
    }

    function onCapture(pcm: Uint8Array) {
        if (stopped) return
        captures.push(pcm.slice())
        if (!busy) drainCaptures()
    }

    function drainCaptures() {
        while (captures.length > 0 && !stopped) {
            const pcm = captures.shift()
            if (!pcm) break
            run(() => acceptCapture(state, pcm))
        }
    }

    function bind(connected: ConnectedSocket) {
        socket = connected
        connected.subscribe({
            message(data) {
                if (!acceptMessages) {
                    early.push({ kind: 'message', data })
                    return
                }
                return onMessage(data)
            },
            close() {
                if (!acceptMessages) early.push({ kind: 'close' })
                else onSocketClose()
            },
        })
    }

    function onSocketClose() {
        if (stopped) return
        run(() => disconnect(state))
    }

    async function onMessage(data: string | Uint8Array) {
        if (stopped) return
        const size = typeof data === 'string' ? utf8Size(data) : data.byteLength
        if (size > limits.maxInboundFrameBytes) {
            run(() => disconnect(state))
            return
        }
        if (typeof data === 'string') {
            const frame = decodeText(data)
            if (!frame) return
            if (frame.type === 'ready') await openAudio(ensureMicrophone)
            if (stopped) return
            notePlayed(state, options.speaker.playedMs())
            run(() => receiveText(state, frame))
            return
        }
        notePlayed(state, options.speaker.playedMs())
        run(() => receiveBinary(state, data))
    }

    // A late native open must finish its cleanup before another clip or call uses the device.
    function openAudio(start: () => Promise<void>) {
        return scope.head === 'apple' || scope.head === 'android' ? queueAudioOpen(start) : start()
    }

    async function openSpeaker() {
        if (stopped) return
        await options.speaker.open()
        if (stopped) options.speaker.close()
    }

    async function ensureMicrophone() {
        if (stopped || state.capture !== 'ok') return
        try {
            const result = await options.microphone.open(onCapture)
            if (stopped) {
                options.microphone.close()
                return
            }
            if (result === 'permission' || result === 'missing' || result === 'failed') {
                state.capture = result
                options.microphone.close()
            }
        } catch {
            state.capture = 'failed'
            options.microphone.close()
        }
    }

    async function open() {
        try {
            if (options.signal?.aborted) return
            if (!scope.current()) throw new Error('This request belongs to another space.')
            const outcome = await probeCall({ ...scope, origin }, fetchImpl, options.signal)
            if (stopped || options.signal?.aborted || outcome.kind === 'aborted') return
            if (!scope.current() || outcome.kind === 'stale') {
                run(() => abandonScope(state))
                return
            }
            if (outcome.kind === 'failed') {
                run(() => noteUnreachable(state, outcome.problem))
                return
            }
            run(() => noteProbe(state, outcome.status, outcome.title))
            probed.resolve()
            if (state.authorization !== 'upgrade') return
            let connected: ConnectedSocket
            try {
                const query = state.upgrade?.query ?? ''
                connected = await options.connect(callSocketUrl(origin, scope.spaceId, scope.threadId, query), scope)
            } catch {
                if (!scope.current()) {
                    run(() => abandonScope(state))
                    return
                }
                run(() => noteSocketFailed(state))
                return
            }
            if (stopped || options.signal?.aborted || !scope.current()) {
                connected.close()
                if (!stopped) run(() => (scope.current() ? hangup(state) : abandonScope(state)))
                return
            }
            bind(connected)
            try {
                await openAudio(openSpeaker)
            } catch {
                if (stopped) {
                    connected.close()
                    return
                }
                acceptMessages = true
                connected.close()
                run(() => noteSocketFailed(state))
                return
            }
            if (stopped) {
                connected.close()
                return
            }
            if (early.some((event) => event.kind === 'close')) {
                run(() => noteSocketAccepted(state))
                onSocketClose()
                return
            }
            run(() => noteSocketAccepted(state))
            acceptMessages = true
            for (const event of early.splice(0)) {
                if (stopped) return
                if (event.kind === 'close') {
                    onSocketClose()
                    return
                }
                await onMessage(event.data)
            }
        } finally {
            probed.resolve()
        }
    }

    return {
        whenProbed: probed.promise,
        start() {
            opening ??= open()
            return opening
        },
        view,
        mute(muted: boolean) {
            run(() => setMuted(state, muted))
        },
        advance(milliseconds: number) {
            run(() => advance(state, milliseconds))
        },
        setVideo(on: boolean) {
            run(() => setVideo(state, on))
        },
        hangup() {
            run(() => hangup(state))
        },
        close() {
            run(() => stop(state))
            // A closed call ignores late probe and socket results, so it never touches audio again.
            teardown()
        },
    }
}

function defaultFetch(): ProbeFetch {
    const candidate = (globalThis as { fetch?: ProbeFetch }).fetch
    if (!candidate) throw new Error('This host has no fetch.')
    return candidate
}

function assertId(value: string, name: string) {
    if (!/^[0-9a-zA-Z-]+$/.test(value)) throw new Error(`The ${name} is not a DroverHand id.`)
}

function utf8Size(text: string): number {
    const encoder = (globalThis as { TextEncoder?: new () => { encode(input: string): Uint8Array } }).TextEncoder
    if (!encoder) return text.length
    return new encoder().encode(text).byteLength
}

function gate() {
    let resolve = () => {}
    let settled = false
    const promise = new Promise<void>((done) => {
        resolve = () => {
            if (settled) return
            settled = true
            done()
        }
    })
    return { promise, resolve }
}

export type { CallState } from './session.ts'
