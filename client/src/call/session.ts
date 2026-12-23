// In-memory call. Hosts use createLiveCall. These steps are what the voice fixtures lock.

import {
    callPath,
    callQuery,
    classifyProbe,
    decodeBase64,
    encodeText,
    hex,
    limits,
    messages,
    readAvatarFrame,
    serverAcceptsAudio,
} from './frames.ts'
import type { CallHead, CaptureAvailability } from './ports.ts'

const bytesPerMs = (limits.sampleRate * limits.bytesPerSample) / 1000
/** Cutting less than this off the end of a finished answer is not talking over it. */
const unheardTailMs = 150

export type CallOptions = {
    spaceId: string
    threadId: string
    reducedMotion: boolean
    offersVideo: boolean
    policyAllowsAvatar: boolean
    narrow: boolean
    cancelsEcho: boolean
    capture: CaptureAvailability
    head: CallHead
    askVideo: boolean
}

type TextOutbound = { kind: 'text'; json: string; frame: Record<string, unknown> }
type AudioOutbound = { kind: 'binary'; role: 'audio'; byteLength: number; pcmHex: string; pcm: Uint8Array }

export type Outbound = TextOutbound | AudioOutbound

type PendingFace = {
    kind: 'still' | 'live' | 'stalled'
    jpeg: Uint8Array | null
    answer: number | null
    audioMs: number | null
}

export type CallState = {
    spaceId: string
    threadId: string
    narrow: boolean
    cancelsEcho: boolean
    capture: CaptureAvailability
    head: CallHead
    askFace: boolean
    offersVideo: boolean
    authorization: 'upgrade' | 'refused' | null
    refusalKind: string | null
    phase: string
    problem: string | null
    endReason: string | null
    note: string | null
    model: string | null
    voice: string | null
    maxMinutes: number | null
    socket: boolean
    microphone: 'open' | 'closed'
    playback: 'open' | 'closed'
    muted: boolean
    videoRequested: boolean
    face: 'still' | 'live' | 'stalled'
    personWords: string
    botWords: string
    answering: boolean
    droppingAnswer: boolean
    /** The server sent the whole of the answer that is playing. */
    answerSaid: boolean
    /** How much sound that answer holds. */
    answerBytes: number
    /** `botWords` is a whole answer, so the next words replace it. */
    wordsSaid: boolean
    answerStartedAt: number
    playedMs: number
    queuedBytes: number
    heldBytes: number
    clock: number
    echoGuardUntil: number
    lastFrameAt: number | null
    holdUntil: number | null
    framesTaken: number
    upgrade: null | {
        method: 'GET'
        path: string
        query: string
        avatar: boolean
        narrow: boolean
        binaryVideo: true
        avatarAcks: true
    }
    outbound: Outbound[]
    held: Uint8Array[]
    toPlay: Uint8Array[]
    flush: boolean
    pendingFace: PendingFace | null
}

const avatarNote = 'The live avatar is unavailable. You can keep talking.'

const microphoneRefused: Record<CallHead, string> = {
    browser: "DroverHand is not allowed to use the microphone. Allow it for this site in the browser's site settings, then try again.",
    android: "DroverHand is not allowed to use the microphone. Allow it for DroverHand in Android's settings, under Apps and Permissions, then try again.",
    apple: 'DroverHand is not allowed to use the microphone. Allow it for DroverHand in Settings, under Privacy and Microphone, then try again.',
    desktop: "DroverHand is not allowed to use the microphone. Allow it for DroverHand in the system's privacy settings, then try again.",
}

export function createCallState(options: CallOptions): CallState {
    const askFace =
        options.askVideo === true &&
        options.reducedMotion !== true &&
        options.offersVideo === true &&
        options.policyAllowsAvatar !== false
    return {
        spaceId: options.spaceId,
        threadId: options.threadId,
        narrow: options.narrow === true,
        cancelsEcho: options.cancelsEcho !== false,
        capture: options.capture,
        head: options.head,
        askFace,
        offersVideo: options.offersVideo === true && options.policyAllowsAvatar !== false && options.reducedMotion !== true,
        authorization: null,
        refusalKind: null,
        phase: 'idle',
        problem: null,
        endReason: null,
        note: null,
        model: null,
        voice: null,
        maxMinutes: null,
        socket: false,
        microphone: 'closed',
        playback: 'closed',
        muted: false,
        videoRequested: askFace,
        face: 'still',
        personWords: '',
        botWords: '',
        answering: false,
        droppingAnswer: false,
        answerSaid: false,
        answerBytes: 0,
        wordsSaid: false,
        answerStartedAt: 0,
        playedMs: 0,
        queuedBytes: 0,
        heldBytes: 0,
        clock: 0,
        echoGuardUntil: 0,
        lastFrameAt: null,
        holdUntil: null,
        framesTaken: 0,
        upgrade: null,
        outbound: [],
        held: [],
        toPlay: [],
        flush: false,
        pendingFace: null,
    }
}

export function observe(state: CallState) {
    const listening = state.phase === 'listening' && state.muted
    return {
        authorization: state.authorization,
        refusalKind: state.refusalKind,
        phase: listening ? 'muted' : state.phase,
        problem: state.problem,
        endReason: state.endReason,
        note: state.note,
        model: state.model,
        voice: state.voice,
        maxMinutes: state.maxMinutes,
        face: state.face,
        videoRequested: state.videoRequested,
        personWords: state.personWords,
        botWords: state.botWords,
        framesTaken: state.framesTaken,
        upgrade: state.upgrade,
        audio: {
            microphone: state.microphone,
            playback: state.playback,
            muted: state.muted,
            echoGuard: guarded(state),
            queuedBytes: state.queuedBytes,
            heldBytes: state.heldBytes,
        },
        outbound: state.outbound.map(copyOutbound),
    }
}

export function takeEffects(state: CallState): { play: Uint8Array[]; flush: boolean; face: PendingFace | null } {
    const effects = { play: state.toPlay, flush: state.flush, face: state.pendingFace }
    state.toPlay = []
    state.flush = false
    state.pendingFace = null
    return effects
}

export function noteProbe(state: CallState, status: number, title: string | null) {
    const verdict = classifyProbe(status)
    state.authorization = verdict.authorization
    state.refusalKind = verdict.authorization === 'refused' ? verdict.kind : null
    if (verdict.authorization === 'refused') {
        state.problem = title ?? ''
        state.phase = 'not-started'
        release(state)
        return
    }
    const avatar = state.askFace
    state.upgrade = {
        method: 'GET',
        path: callPath(state.spaceId, state.threadId),
        query: callQuery({ avatar, narrow: state.narrow }),
        avatar,
        narrow: avatar && state.narrow,
        binaryVideo: true,
        avatarAcks: true,
    }
    state.phase = 'connecting'
}

export function noteUnreachable(state: CallState, problem: string) {
    state.problem = problem
    state.phase = 'not-started'
    release(state)
}

export function noteSocketAccepted(state: CallState) {
    if (state.authorization !== 'upgrade' || state.socket) {
        throw new Error('The socket is accepted only after a probe that would upgrade.')
    }
    state.socket = true
    state.playback = 'open'
}

export function noteSocketFailed(state: CallState) {
    if (state.authorization !== 'upgrade' || state.socket) {
        throw new Error('A socket failure follows a probe and precedes accept.')
    }
    state.problem = 'The call could not be connected. Try again.'
    state.phase = 'not-started'
    release(state)
}

export function abandonScope(state: CallState) {
    state.problem = 'This request belongs to another space.'
    state.authorization = null
    state.refusalKind = null
    state.upgrade = null
    state.phase = 'idle'
    release(state)
}

export function receiveText(state: CallState, frame: Record<string, unknown>) {
    if (!state.socket) throw new Error('A frame arrives only on an accepted socket.')
    applyText(state, frame)
}

export function receiveBinary(state: CallState, bytes: Uint8Array) {
    if (!state.socket) throw new Error('A frame arrives only on an accepted socket.')
    const picture = readAvatarFrame(bytes)
    if (!picture) {
        receiveAudio(state, bytes)
        return
    }
    ackFrame(state)
    if (!state.videoRequested) return
    showFace(state, picture)
}

export function setMuted(state: CallState, muted: boolean) {
    if (!inCall(state) || state.phase === 'connecting') return
    state.muted = muted
}

export function acceptCapture(state: CallState, pcm: Uint8Array) {
    const live = state.microphone === 'open' && state.phase !== 'ended' && state.phase !== 'not-started'
    if (!live || state.muted || guarded(state) || !serverAcceptsAudio(pcm.byteLength)) return
    const copy = pcm.slice()
    state.outbound.push({ kind: 'binary', role: 'audio', byteLength: copy.byteLength, pcmHex: hex(copy), pcm: copy })
}

export function notePlayed(state: CallState, playedMs: number) {
    if (Number.isFinite(playedMs) && playedMs >= 0) state.playedMs = playedMs
}

export function advance(state: CallState, milliseconds: number) {
    if (!Number.isFinite(milliseconds) || milliseconds <= 0) return
    state.clock += milliseconds
    if (state.holdUntil !== null && state.clock >= state.holdUntil) playHeld(state)
    if (state.face === 'live' && state.lastFrameAt !== null && state.clock - state.lastFrameAt >= limits.avatarStallMs) {
        stallFace(state)
    }
}

export function hangup(state: CallState) {
    if (state.phase === 'connecting') {
        release(state)
        state.phase = 'idle'
        return
    }
    if (inCall(state)) pushText(state, { type: messages.hangup })
}

/** Connecting cancels with no frame. An open call sends hangup and ends locally. */
export function stop(state: CallState) {
    if (state.phase === 'connecting') {
        hangup(state)
        return
    }
    if (!inCall(state)) return
    pushText(state, { type: messages.hangup })
    finish(state, 'hung_up')
}

export function disconnect(state: CallState) {
    if (state.socket && inCall(state)) finish(state, 'server')
}

export function setVideo(state: CallState, on: boolean) {
    if (!state.socket || !inCall(state) || !state.offersVideo) return
    state.videoRequested = on
    state.face = 'still'
    state.note = null
    state.lastFrameAt = null
    state.pendingFace = { kind: 'still', jpeg: null, answer: null, audioMs: null }
    playHeld(state)
    pushText(state, { type: on ? messages.videoOn : messages.videoOff })
}

function applyText(state: CallState, frame: Record<string, unknown>) {
    const type = frame.type
    if (typeof type !== 'string') return
    if (type === messages.ready) {
        applyReady(state, frame)
        return
    }
    if (type === messages.personStarted) {
        state.problem = null
        clearAnswerHold(state)
        if (state.answering) {
            const heardMs = Math.max(0, state.playedMs - state.answerStartedAt)
            state.toPlay = []
            state.flush = true
            const heardAll = state.answerSaid && heardMs + unheardTailMs >= answerMs(state)
            state.queuedBytes = 0
            state.answering = false
            // An answer said to its end sends no more sound: what comes next is the next answer.
            state.droppingAnswer = !state.answerSaid
            state.phase = 'listening'
            if (!heardAll) pushText(state, { type: messages.interrupt, heardMs: Math.floor(heardMs) })
            return
        }
        state.phase = 'listening'
        return
    }
    if (type === messages.personSaid) {
        state.problem = null
        state.personWords = text(frame.text)
        state.droppingAnswer = false
        if (!state.answering) state.phase = 'thinking'
        return
    }
    if (type === messages.botSaying) {
        if (state.droppingAnswer) return
        state.problem = null
        beginAnswer(state)
        state.botWords = (state.wordsSaid ? '' : state.botWords) + text(frame.text)
        state.wordsSaid = false
        state.phase = 'speaking'
        return
    }
    if (type === messages.botSaid) {
        state.droppingAnswer = false
        state.answerSaid = true
        state.wordsSaid = true
        const said = text(frame.text)
        if (said.length > 0) {
            state.problem = null
            state.botWords = said
        }
        return
    }
    if (type === messages.avatarFrame) {
        if (typeof frame.jpeg !== 'string' || frame.jpeg.length === 0) return
        ackFrame(state)
        const jpeg = bytesOf(frame.jpeg)
        if (!state.videoRequested || !jpeg) return
        showFace(state, {
            jpeg,
            answer: numberOrNull(frame.avatarAnswer),
            audioMs: numberOrNull(frame.avatarAudioMs),
        })
        return
    }
    if (type === messages.avatarStalled) {
        if (state.videoRequested) stallFace(state)
        return
    }
    if (type === messages.avatarUnavailable) {
        if (state.videoRequested) loseFace(state)
        return
    }
    if (type === messages.failed) {
        state.problem = text(frame.message)
        return
    }
    if (type === messages.ended) finish(state, typeof frame.reason === 'string' ? frame.reason : 'server')
}

function applyReady(state: CallState, frame: Record<string, unknown>) {
    if (state.capture !== 'ok') {
        state.problem = microphoneSentence(state.capture, state.head)
        release(state)
        state.phase = 'not-started'
        return
    }
    state.model = typeof frame.model === 'string' ? frame.model : ''
    state.voice = typeof frame.voice === 'string' ? frame.voice : ''
    state.maxMinutes = numberOrNull(frame.maxMinutes)
    state.microphone = 'open'
    state.phase = 'listening'
}

function receiveAudio(state: CallState, pcm: Uint8Array) {
    if (state.droppingAnswer || state.playback !== 'open' || pcm.byteLength === 0) return
    state.problem = null
    beginAnswer(state)
    state.answerBytes += pcm.byteLength
    const copy = pcm.slice()
    const startHold = state.videoRequested && state.face === 'live' && state.queuedBytes === 0 && state.heldBytes === 0
    if (startHold || state.heldBytes > 0) holdAudio(state, copy)
    else queuePlayback(state, copy)
    state.phase = 'speaking'
}

function inCall(state: CallState): boolean {
    return state.phase === 'connecting' || state.phase === 'listening' || state.phase === 'thinking' || state.phase === 'speaking'
}

function release(state: CallState) {
    state.socket = false
    state.microphone = 'closed'
    state.playback = 'closed'
    state.queuedBytes = 0
    state.heldBytes = 0
    state.held = []
    state.toPlay = []
    state.echoGuardUntil = 0
    state.holdUntil = null
}

function finish(state: CallState, reason: string) {
    if (!inCall(state)) return
    state.endReason = reason
    if (reason === 'time_limit') state.problem = timeLimitSentence(state.maxMinutes)
    else if (reason === 'provider') state.problem = state.problem ?? 'The speech provider ended the call. Call again to go on.'
    else if (reason !== 'hung_up') state.problem = state.problem ?? 'The call was disconnected. Call again to go on.'
    release(state)
    state.phase = 'ended'
}

function clearAnswerHold(state: CallState) {
    state.held = []
    state.heldBytes = 0
    state.holdUntil = null
}

function queuePlayback(state: CallState, pcm: Uint8Array) {
    const wasPlaying = state.queuedBytes > 0
    state.queuedBytes += pcm.byteLength
    state.toPlay.push(pcm)
    if (!state.cancelsEcho && !wasPlaying) state.echoGuardUntil = state.clock + limits.echoGuardMs
}

function playHeld(state: CallState) {
    state.holdUntil = null
    if (state.heldBytes === 0) return
    for (const chunk of state.held) queuePlayback(state, chunk)
    state.held = []
    state.heldBytes = 0
}

function holdAudio(state: CallState, pcm: Uint8Array) {
    if (state.holdUntil === null) state.holdUntil = state.clock + limits.faceWaitMs
    state.held.push(pcm)
    state.heldBytes += pcm.byteLength
}

function beginAnswer(state: CallState) {
    if (state.answering && !state.answerSaid) return
    if (state.answering) {
        // The next answer is heard once the one before it has played out.
        state.answerStartedAt = Math.max(state.playedMs, state.answerStartedAt + answerMs(state))
    } else {
        state.answerStartedAt = state.playedMs
        state.botWords = ''
        state.wordsSaid = false
    }
    state.answering = true
    state.answerSaid = false
    state.answerBytes = 0
}

function answerMs(state: CallState): number {
    return state.answerBytes / bytesPerMs
}

function pushText(state: CallState, frame: Record<string, unknown>) {
    state.outbound.push({ kind: 'text', json: encodeText(frame), frame })
}

function ackFrame(state: CallState) {
    state.framesTaken += 1
    pushText(state, { type: messages.avatarAck, frames: state.framesTaken })
}

function showFace(state: CallState, picture: { jpeg: Uint8Array; answer: number | null; audioMs: number | null }) {
    state.face = 'live'
    state.note = null
    state.lastFrameAt = state.clock
    state.pendingFace = { kind: 'live', jpeg: picture.jpeg, answer: picture.answer, audioMs: picture.audioMs }
    if (picture.audioMs !== null) playHeld(state)
}

function stallFace(state: CallState) {
    playHeld(state)
    state.face = 'stalled'
    state.note = avatarNote
    state.lastFrameAt = null
    state.pendingFace = { kind: 'stalled', jpeg: null, answer: null, audioMs: null }
}

function loseFace(state: CallState) {
    playHeld(state)
    state.videoRequested = false
    state.face = 'still'
    state.note = avatarNote
    state.lastFrameAt = null
    state.pendingFace = { kind: 'still', jpeg: null, answer: null, audioMs: null }
}

function guarded(state: CallState): boolean {
    return state.echoGuardUntil !== 0 && state.clock < state.echoGuardUntil
}

function microphoneSentence(capture: CaptureAvailability, head: CallHead): string {
    if (capture === 'permission') return microphoneRefused[head] ?? microphoneRefused.desktop
    if (capture === 'missing') return 'This device has no microphone DroverHand can use. Connect one and try again.'
    return 'The microphone stopped working. Check it and try again.'
}

function timeLimitSentence(minutes: number | null): string {
    if (minutes === null) return "The call reached this server's time limit. Call again to go on."
    const amount = minutes === 1 ? '1 minute' : `${minutes} minutes`
    return `The call reached this server's limit of ${amount}. Call again to go on.`
}

function text(value: unknown): string {
    return typeof value === 'string' ? value : ''
}

function numberOrNull(value: unknown): number | null {
    return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function bytesOf(value: string): Uint8Array | null {
    try {
        const bytes = decodeBase64(value)
        return bytes.byteLength > 0 ? bytes : null
    } catch {
        return null
    }
}

function copyOutbound(item: Outbound) {
    if (item.kind === 'text') return { kind: item.kind, json: item.json, frame: item.frame }
    return { kind: item.kind, role: item.role, byteLength: item.byteLength, pcmHex: item.pcmHex }
}
