// Client reading of the live call socket at the shared baseline.
// Platform capture and playback are ports. Authorization is the HTTP probe.
// This module opens neither a socket nor a microphone.

export const sampleSpaceId = '00000000-0000-4000-8000-000000000001'
export const sampleThreadId = '00000000-0000-4000-8000-000000000002'

export const limits = {
    sampleRate: 24000,
    bytesPerSample: 2,
    channels: 1,
    maxAudioFrameBytes: 256 * 1024,
    maxTextFrameBytes: 1024,
    maxInboundFrameBytes: 1024 * 1024,
    maxQueuedFrames: 512,
    maxAvatarFramesInFlight: 3,
    avatarStallMs: 4000,
    firstPictureTimeoutMs: 15000,
    faceWaitMs: 1000,
    echoGuardMs: 600,
    avatarFrameLifetimeMs: 250,
    talkingReportTimeoutMs: 2000,
}

const bytesPerMs = (limits.sampleRate * limits.bytesPerSample) / 1000
// Cutting less than this off the end of a finished answer is not talking over it.
const unheardTailMs = 150

export const messages = {
    interrupt: 'interrupt',
    hangup: 'hangup',
    videoOn: 'video_on',
    videoOff: 'video_off',
    avatarAck: 'avatar_ack',
    ready: 'ready',
    personStarted: 'person_started',
    personSaid: 'person_said',
    botSaying: 'bot_saying',
    botSaid: 'bot_said',
    avatarFrame: 'avatar_frame',
    avatarStalled: 'avatar_stalled',
    avatarUnavailable: 'avatar_unavailable',
    failed: 'failed',
    ended: 'ended',
}

export const endReasons = ['hung_up', 'time_limit', 'provider', 'server']

const textKeys = [
    'type',
    'model',
    'voice',
    'maxMinutes',
    'text',
    'jpeg',
    'avatarAudioMs',
    'avatarAnswer',
    'message',
    'reason',
    'heardMs',
    'frames',
]

const magic = Buffer.from([0x44, 0x52, 0x56, 0x46, 0x00, 0x01, 0xfa, 0xce])
const hasAnswerFlag = 0x01
const hasAudioMsFlag = 0x02
const fixedHeader = 13

const avatarUnavailableNote = 'The live avatar is unavailable. You can keep talking.'

const microphoneRefused = {
    browser: "DroverHand is not allowed to use the microphone. Allow it for this site in the browser's site settings, then try again.",
    android: "DroverHand is not allowed to use the microphone. Allow it for DroverHand in Android's settings, under Apps and Permissions, then try again.",
    apple: 'DroverHand is not allowed to use the microphone. Allow it for DroverHand in Settings, under Privacy and Microphone, then try again.',
    desktop: "DroverHand is not allowed to use the microphone. Allow it for DroverHand in the system's privacy settings, then try again.",
}

const probeStatus = {
    400: 'invalid',
    403: 'forbidden',
    404: 'not-found',
    409: 'not-ready',
    426: 'upgrade',
    502: 'provider',
}

export function callPath(spaceId, threadId) {
    return `/api/spaces/${spaceId}/threads/${threadId}/call`
}

// Query order matches Drover.Client.DroverApi.OpenCall.
export function callQuery({ avatar = false, narrow = false } = {}) {
    const parts = []
    if (avatar) {
        parts.push('avatar=1')
    }

    if (avatar && narrow) {
        parts.push('video=narrow')
    }

    parts.push('vf=bin', 'va=1')
    return parts.join('&')
}

export function classifyProbe(status) {
    if (status === 426) {
        return { authorization: 'upgrade', openAudio: false }
    }

    return {
        authorization: 'refused',
        openAudio: false,
        kind: probeStatus[status] ?? 'refused',
    }
}

export function serverAcceptsAudio(byteLength) {
    return byteLength > 0 && byteLength <= limits.maxAudioFrameBytes
}

export function serverAcceptsCommand(byteLength) {
    return byteLength > 0 && byteLength <= limits.maxTextFrameBytes
}

export function clientEndsOversizedInbound(byteLength) {
    return byteLength > limits.maxInboundFrameBytes
}

export function avatarSendHeld(sent, shown) {
    return sent - shown >= limits.maxAvatarFramesInFlight
}

export function encodeText(frame) {
    const ordered = {}
    for (const key of textKeys) {
        if (frame[key] !== undefined && frame[key] !== null) {
            ordered[key] = frame[key]
        }
    }

    return JSON.stringify(ordered)
}

export function decodeText(bytes) {
    try {
        const frame = JSON.parse(Buffer.from(bytes).toString('utf8'))
        if (!frame || typeof frame.type !== 'string') {
            return null
        }

        return frame
    } catch {
        return null
    }
}

export function writeAvatarFrame(jpeg, answer = null, audioMs = null) {
    const picture = Buffer.from(jpeg)
    if (picture.length === 0) {
        throw new Error('An avatar picture is not empty.')
    }

    const extra = (answer === null ? 0 : 8) + (audioMs === null ? 0 : 4)
    const out = Buffer.alloc(fixedHeader + extra + picture.length)
    magic.copy(out, 0)
    let flags = 0
    if (answer !== null) {
        flags |= hasAnswerFlag
    }

    if (audioMs !== null) {
        flags |= hasAudioMsFlag
    }

    out[8] = flags
    out.writeInt32LE(picture.length, 9)
    let offset = fixedHeader
    if (answer !== null) {
        out.writeBigInt64LE(BigInt(answer), offset)
        offset += 8
    }

    if (audioMs !== null) {
        out.writeInt32LE(audioMs, offset)
        offset += 4
    }

    picture.copy(out, offset)
    return out
}

export function readAvatarFrame(frame) {
    const bytes = Buffer.from(frame)
    if (bytes.length <= fixedHeader || !bytes.subarray(0, magic.length).equals(magic)) {
        return null
    }

    const flags = bytes[8]
    if ((flags & ~(hasAnswerFlag | hasAudioMsFlag)) !== 0) {
        return null
    }

    const jpegLength = bytes.readInt32LE(9)
    if (jpegLength <= 0) {
        return null
    }

    const hasAnswer = (flags & hasAnswerFlag) !== 0
    const hasAudioMs = (flags & hasAudioMsFlag) !== 0
    const required = fixedHeader + (hasAnswer ? 8 : 0) + (hasAudioMs ? 4 : 0) + jpegLength
    if (required !== bytes.length) {
        return null
    }

    let offset = fixedHeader
    let answer = null
    let audioMs = null
    if (hasAnswer) {
        answer = Number(bytes.readBigInt64LE(offset))
        offset += 8
    }

    if (hasAudioMs) {
        audioMs = bytes.readInt32LE(offset)
        offset += 4
    }

    return { jpeg: bytes.subarray(offset, offset + jpegLength), answer, audioMs }
}

export function pcmByteLength(milliseconds) {
    return milliseconds * limits.sampleRate * limits.bytesPerSample / 1000
}

function hex(bytes) {
    return Buffer.from(bytes).toString('hex')
}

function fromHex(value) {
    return Buffer.from(value, 'hex')
}

function microphoneSentence(capture, head) {
    if (capture === 'permission') {
        return microphoneRefused[head] ?? microphoneRefused.desktop
    }

    if (capture === 'missing') {
        return 'This device has no microphone DroverHand can use. Connect one and try again.'
    }

    return 'The microphone stopped working. Check it and try again.'
}

function timeLimitSentence(minutes) {
    if (minutes === null || minutes === undefined) {
        return "The call reached this server's time limit. Call again to go on."
    }

    const amount = minutes === 1 ? '1 minute' : `${minutes} minutes`
    return `The call reached this server's limit of ${amount}. Call again to go on.`
}

function asksForFace(options) {
    return options.askVideo === true
        && options.reducedMotion !== true
        && options.offersVideo === true
        && options.policyAllowsAvatar !== false
}

export function createSession(options = {}) {
    const askFace = asksForFace(options)
    return {
        spaceId: options.spaceId ?? sampleSpaceId,
        threadId: options.threadId ?? sampleThreadId,
        reducedMotion: options.reducedMotion === true,
        offersVideo: options.offersVideo === true && options.policyAllowsAvatar !== false && options.reducedMotion !== true,
        narrow: options.narrow === true,
        cancelsEcho: options.cancelsEcho !== false,
        capture: options.capture ?? 'ok',
        head: options.head ?? 'desktop',
        askFace,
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
        answerStartedAt: 0,
        playedMs: 0,
        answerSaid: false,
        answerBytes: 0,
        wordsSaid: false,
        queuedBytes: 0,
        heldBytes: 0,
        clock: 0,
        echoGuardUntil: 0,
        lastFrameAt: null,
        holdUntil: null,
        framesTaken: 0,
        upgrade: null,
        outbound: [],
    }
}

function inCall(session) {
    return session.phase === 'connecting'
        || session.phase === 'listening'
        || session.phase === 'thinking'
        || session.phase === 'speaking'
}

function release(session) {
    session.socket = false
    session.microphone = 'closed'
    session.playback = 'closed'
    session.queuedBytes = 0
    session.heldBytes = 0
    session.echoGuardUntil = 0
}

function finish(session, reason) {
    if (!inCall(session)) {
        return
    }

    session.endReason = reason
    if (reason === 'time_limit') {
        session.problem = timeLimitSentence(session.maxMinutes)
    } else if (reason === 'provider') {
        session.problem = session.problem ?? 'The speech provider ended the call. Call again to go on.'
    } else if (reason !== 'hung_up') {
        session.problem = session.problem ?? 'The call was disconnected. Call again to go on.'
    }

    release(session)
    session.phase = 'ended'
}

function show(session, phase) {
    session.phase = phase
}

function clearAnswerHold(session) {
    session.heldBytes = 0
    session.holdUntil = null
}

function queuePlayback(session, byteLength) {
    const wasPlaying = session.queuedBytes > 0
    session.queuedBytes += byteLength
    if (!session.cancelsEcho && !wasPlaying) {
        session.echoGuardUntil = session.clock + limits.echoGuardMs
    }
}

function playHeld(session) {
    session.holdUntil = null
    if (session.heldBytes === 0) {
        return
    }

    queuePlayback(session, session.heldBytes)
    session.heldBytes = 0
}

function holdAudio(session, byteLength) {
    if (session.holdUntil === null) {
        session.holdUntil = session.clock + limits.faceWaitMs
    }

    session.heldBytes += byteLength
}

function beginAnswer(session) {
    if (session.answering && !session.answerSaid) {
        return
    }

    if (session.answering) {
        // The next answer is heard once the one before it has played out.
        session.answerStartedAt = Math.max(session.playedMs, session.answerStartedAt + answerMs(session))
    } else {
        session.answerStartedAt = session.playedMs
        session.botWords = ''
        session.wordsSaid = false
    }

    session.answering = true
    session.answerSaid = false
    session.answerBytes = 0
}

function answerMs(session) {
    return session.answerBytes / bytesPerMs
}

function pushText(session, frame) {
    session.outbound.push({ kind: 'text', json: encodeText(frame), frame })
}

function ackFrame(session) {
    session.framesTaken += 1
    pushText(session, { type: messages.avatarAck, frames: session.framesTaken })
}

function     showFace(session, { audioMs = null } = {}) {
    session.face = 'live'
    session.note = null
    session.lastFrameAt = session.clock
    if (audioMs !== null) {
        playHeld(session)
    }
}

function stallFace(session) {
    playHeld(session)
    session.face = 'stalled'
    session.note = avatarUnavailableNote
    session.lastFrameAt = null
}

function loseFace(session) {
    playHeld(session)
    session.videoRequested = false
    session.face = 'still'
    session.note = avatarUnavailableNote
    session.lastFrameAt = null
}

function applyReady(session, frame) {
    if (session.capture !== 'ok') {
        session.problem = microphoneSentence(session.capture, session.head)
        release(session)
        session.phase = 'not-started'
        return
    }

    session.model = frame.model ?? ''
    session.voice = frame.voice ?? ''
    session.maxMinutes = frame.maxMinutes ?? null
    session.microphone = 'open'
    show(session, 'listening')
}

function applyText(session, frame) {
    if (!frame?.type) {
        return
    }

    if (frame.type === messages.ready) {
        applyReady(session, frame)
        return
    }

    if (frame.type === messages.personStarted) {
        session.problem = null
        clearAnswerHold(session)
        if (session.answering) {
            const heardMs = Math.max(0, session.playedMs - session.answerStartedAt)
            const heardAll = session.answerSaid && heardMs + unheardTailMs >= answerMs(session)
            session.queuedBytes = 0
            session.answering = false
            // An answer said to its end sends no more sound: what comes next is the next answer.
            session.droppingAnswer = !session.answerSaid
            show(session, 'listening')
            if (!heardAll) {
                pushText(session, { type: messages.interrupt, heardMs: Math.floor(heardMs) })
            }

            return
        }

        show(session, 'listening')
        return
    }

    if (frame.type === messages.personSaid) {
        session.problem = null
        session.personWords = frame.text ?? ''
        session.droppingAnswer = false
        if (!session.answering) {
            show(session, 'thinking')
        }

        return
    }

    if (frame.type === messages.botSaying) {
        if (session.droppingAnswer) {
            return
        }

        session.problem = null
        beginAnswer(session)
        session.botWords = (session.wordsSaid ? '' : session.botWords) + (frame.text ?? '')
        session.wordsSaid = false
        show(session, 'speaking')
        return
    }

    if (frame.type === messages.botSaid) {
        session.droppingAnswer = false
        session.answerSaid = true
        session.wordsSaid = true
        if ((frame.text ?? '').length > 0) {
            session.problem = null
            session.botWords = frame.text
        }

        return
    }

    if (frame.type === messages.avatarFrame) {
        if (!frame.jpeg) {
            return
        }

        ackFrame(session)
        if (!session.videoRequested) {
            return
        }

        showFace(session, { answer: frame.avatarAnswer ?? null, audioMs: frame.avatarAudioMs ?? null })
        return
    }

    if (frame.type === messages.avatarStalled) {
        if (session.videoRequested) {
            stallFace(session)
        }

        return
    }

    if (frame.type === messages.avatarUnavailable) {
        if (session.videoRequested) {
            loseFace(session)
        }

        return
    }

    if (frame.type === messages.failed) {
        session.problem = frame.message ?? ''
        return
    }

    if (frame.type === messages.ended) {
        finish(session, frame.reason ?? 'server')
    }
}

function applyAudio(session, byteLength) {
    if (session.droppingAnswer || session.playback !== 'open' || byteLength === 0) {
        return
    }

    session.problem = null
    beginAnswer(session)
    session.answerBytes += byteLength
    const startHold = session.videoRequested && session.face === 'live' && session.queuedBytes === 0 && session.heldBytes === 0
    if (startHold || session.heldBytes > 0) {
        holdAudio(session, byteLength)
    } else {
        queuePlayback(session, byteLength)
    }

    show(session, 'speaking')
}

function applyAvatarBinary(session, picture) {
    ackFrame(session)
    if (!session.videoRequested) {
        return
    }

    showFace(session, picture)
}

function tickStall(session) {
    if (session.face !== 'live' || session.lastFrameAt === null) {
        return
    }

    if (session.clock - session.lastFrameAt >= limits.avatarStallMs) {
        stallFace(session)
    }
}

function guarded(session) {
    return session.echoGuardUntil !== 0 && session.clock < session.echoGuardUntil
}

export function observe(session) {
    const listening = session.phase === 'listening' && session.muted
    return {
        authorization: session.authorization,
        refusalKind: session.refusalKind,
        phase: listening ? 'muted' : session.phase,
        problem: session.problem,
        endReason: session.endReason,
        note: session.note,
        model: session.model,
        voice: session.voice,
        maxMinutes: session.maxMinutes,
        face: session.face,
        videoRequested: session.videoRequested,
        personWords: session.personWords,
        botWords: session.botWords,
        framesTaken: session.framesTaken,
        upgrade: session.upgrade,
        audio: {
            microphone: session.microphone,
            playback: session.playback,
            muted: session.muted,
            echoGuard: guarded(session),
            queuedBytes: session.queuedBytes,
            heldBytes: session.heldBytes,
        },
        outbound: session.outbound,
    }
}

const actions = [
    'probe',
    'accept',
    'receive',
    'mute',
    'capture',
    'playedMs',
    'advance',
    'hangup',
    'disconnect',
    'video',
    'socketFailed',
]

export function applyStep(session, step) {
    const chosen = actions.filter(name => Object.hasOwn(step, name))
    if (chosen.length !== 1) {
        throw new Error(`A protocol step needs one action, found ${chosen.join(', ') || 'none'}.`)
    }

    session.outbound = []
    const action = chosen[0]
    if (action === 'probe') {
        const status = step.probe.status
        const verdict = classifyProbe(status)
        session.authorization = verdict.authorization
        session.refusalKind = verdict.kind ?? null
        if (verdict.authorization === 'refused') {
            session.problem = step.probe.title ?? ''
            session.phase = 'not-started'
            release(session)
        } else {
            const avatar = session.askFace
            session.upgrade = {
                method: 'GET',
                path: callPath(session.spaceId, session.threadId),
                query: callQuery({ avatar, narrow: session.narrow }),
                avatar,
                narrow: avatar && session.narrow,
                binaryVideo: true,
                avatarAcks: true,
            }
            session.phase = 'connecting'
        }
    } else if (action === 'accept') {
        if (session.authorization !== 'upgrade' || session.socket) {
            throw new Error('The socket is accepted only after a probe that would upgrade.')
        }

        session.socket = true
        session.playback = 'open'
    } else if (action === 'socketFailed') {
        if (session.authorization !== 'upgrade' || session.socket) {
            throw new Error('A socket failure follows a probe and precedes accept.')
        }

        session.problem = 'The call could not be connected. Try again.'
        session.phase = 'not-started'
        release(session)
    } else if (action === 'receive') {
        if (!session.socket) {
            throw new Error('A frame arrives only on an accepted socket.')
        }

        const incoming = step.receive
        if (incoming.kind === 'text') {
            applyText(session, incoming.frame)
        } else if (incoming.kind === 'audio') {
            applyAudio(session, fromHex(incoming.pcmHex.repeat(incoming.repeat ?? 1)).length)
        } else if (incoming.kind === 'avatar') {
            const jpeg = fromHex(incoming.jpegHex)
            const packed = writeAvatarFrame(jpeg, incoming.answer ?? null, incoming.audioMs ?? null)
            const read = readAvatarFrame(packed)
            if (!read) {
                throw new Error('The avatar fixture did not round-trip.')
            }

            applyAvatarBinary(session, { answer: incoming.answer ?? null, audioMs: incoming.audioMs ?? null })
        } else {
            throw new Error(`Unknown frame kind ${incoming.kind}.`)
        }
    } else if (action === 'mute') {
        if (!inCall(session) || session.phase === 'connecting') {
            return observe(session)
        }

        session.muted = step.mute
    } else if (action === 'capture') {
        const samples = fromHex(step.capture.pcmHex)
        const live = session.microphone === 'open' && session.phase !== 'ended' && session.phase !== 'not-started'
        if (live && !session.muted && !guarded(session) && serverAcceptsAudio(samples.length)) {
            session.outbound.push({ kind: 'binary', role: 'audio', byteLength: samples.length, pcmHex: hex(samples) })
        }
    } else if (action === 'playedMs') {
        session.playedMs = step.playedMs
    } else if (action === 'advance') {
        session.clock += step.advance
        if (session.holdUntil !== null && session.clock >= session.holdUntil) {
            playHeld(session)
        }

        tickStall(session)
    } else if (action === 'hangup') {
        if (session.phase === 'connecting') {
            release(session)
            session.phase = 'idle'
        } else if (inCall(session)) {
            pushText(session, { type: messages.hangup })
        }
    } else if (action === 'disconnect') {
        if (session.socket && inCall(session)) {
            finish(session, 'server')
        }
    } else if (action === 'video') {
        if (!session.socket || !inCall(session) || !session.offersVideo) {
            return observe(session)
        }

        session.videoRequested = step.video
        session.face = 'still'
        session.note = null
        session.lastFrameAt = null
        playHeld(session)
        pushText(session, { type: step.video ? messages.videoOn : messages.videoOff })
    }

    return observe(session)
}

export function matches(actual, expected, path = 'expect') {
    if (expected === null || typeof expected !== 'object') {
        if (actual !== expected) {
            throw new Error(`${path}: ${JSON.stringify(actual)} !== ${JSON.stringify(expected)}`)
        }

        return
    }

    if (Array.isArray(expected)) {
        if (!Array.isArray(actual) || actual.length !== expected.length) {
            throw new Error(`${path}: ${JSON.stringify(actual)} !== ${JSON.stringify(expected)}`)
        }

        expected.forEach((item, index) => matches(actual[index], item, `${path}[${index}]`))
        return
    }

    for (const [key, value] of Object.entries(expected)) {
        matches(actual?.[key], value, `${path}.${key}`)
    }
}

export function runCase(spec) {
    const session = createSession(spec.session)
    for (const [index, step] of (spec.steps ?? []).entries()) {
        let seen
        try {
            seen = applyStep(session, step)
        } catch (error) {
            throw new Error(`${spec.name ?? spec.id} step ${index + 1}: ${error.message}`)
        }

        if (step.expect) {
            try {
                matches(seen, step.expect)
            } catch (error) {
                throw new Error(`${spec.name ?? spec.id} step ${index + 1}: ${error.message}`)
            }
        }
    }

    return observe(session)
}

export function assertNoSecretValues(value) {
    const text = JSON.stringify(value)
    if (/sk-|bearer\s+|api[_-]?key"\s*:\s*"|password"\s*:\s*"|secret"\s*:\s*"/i.test(text)) {
        throw new Error('A fixture contains a secret value.')
    }
}
