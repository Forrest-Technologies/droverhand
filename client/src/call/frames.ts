// Byte layout for a live call. Matches contracts/voice without opening a socket.

export const limits = {
    sampleRate: 24000,
    bytesPerSample: 2,
    channels: 1,
    maxAudioFrameBytes: 256 * 1024,
    maxTextFrameBytes: 1024,
    maxInboundFrameBytes: 1024 * 1024,
    maxAvatarFramesInFlight: 3,
    avatarStallMs: 4000,
    firstPictureTimeoutMs: 15000,
    faceWaitMs: 1000,
    echoGuardMs: 600,
} as const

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
} as const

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
] as const

const magic = [0x44, 0x52, 0x56, 0x46, 0x00, 0x01, 0xfa, 0xce]
const hasAnswerFlag = 0x01
const hasAudioMsFlag = 0x02
const fixedHeader = 13

const probeKind: Record<number, string> = {
    400: 'invalid',
    403: 'forbidden',
    404: 'not-found',
    409: 'not-ready',
    426: 'upgrade',
    502: 'provider',
}

export type ProbeClass =
    | { authorization: 'upgrade'; openAudio: false }
    | { authorization: 'refused'; openAudio: false; kind: string }

export function callPath(spaceId: string, threadId: string): string {
    return `/api/spaces/${encodeURIComponent(spaceId)}/threads/${encodeURIComponent(threadId)}/call`
}

/** Sibling of the call probe. Only a literal `videoAvailable: true` authorizes a face. */
export function callCapabilitiesPath(spaceId: string, threadId: string): string {
    return `${callPath(spaceId, threadId)}/capabilities`
}

/** Query order matches the typed client's OpenCall: avatar, video, vf, va. */
export function callQuery(options: { avatar?: boolean; narrow?: boolean } = {}): string {
    const parts: string[] = []
    if (options.avatar) parts.push('avatar=1')
    if (options.avatar && options.narrow) parts.push('video=narrow')
    parts.push('vf=bin', 'va=1')
    return parts.join('&')
}

export function classifyProbe(status: number): ProbeClass {
    if (status === 426) return { authorization: 'upgrade', openAudio: false }
    return { authorization: 'refused', openAudio: false, kind: probeKind[status] ?? 'refused' }
}

export function serverAcceptsAudio(byteLength: number): boolean {
    return byteLength > 0 && byteLength <= limits.maxAudioFrameBytes
}

export function encodeText(frame: Record<string, unknown>): string {
    const ordered: Record<string, unknown> = {}
    for (const key of textKeys) {
        const value = frame[key]
        if (value !== undefined && value !== null) ordered[key] = value
    }
    return JSON.stringify(ordered)
}

export function decodeText(bytes: Uint8Array | string): Record<string, unknown> | null {
    try {
        const text = typeof bytes === 'string' ? bytes : decodeUtf8(bytes)
        const frame = JSON.parse(text) as unknown
        if (!frame || typeof frame !== 'object' || Array.isArray(frame)) return null
        const record = frame as Record<string, unknown>
        if (typeof record.type !== 'string') return null
        return record
    } catch {
        return null
    }
}

export function readAvatarFrame(
    frame: Uint8Array,
): { jpeg: Uint8Array; answer: number | null; audioMs: number | null } | null {
    if (frame.byteLength <= fixedHeader) return null
    for (let index = 0; index < magic.length; index += 1) {
        if (frame[index] !== magic[index]) return null
    }
    const flags = frame[8] ?? 0
    if ((flags & ~(hasAnswerFlag | hasAudioMsFlag)) !== 0) return null
    const view = new DataView(frame.buffer, frame.byteOffset, frame.byteLength)
    const jpegLength = view.getInt32(9, true)
    if (jpegLength <= 0) return null
    const hasAnswer = (flags & hasAnswerFlag) !== 0
    const hasAudioMs = (flags & hasAudioMsFlag) !== 0
    const required = fixedHeader + (hasAnswer ? 8 : 0) + (hasAudioMs ? 4 : 0) + jpegLength
    if (required !== frame.byteLength) return null
    let offset = fixedHeader
    let answer: number | null = null
    let audioMs: number | null = null
    if (hasAnswer) {
        answer = Number(view.getBigInt64(offset, true))
        offset += 8
    }
    if (hasAudioMs) {
        audioMs = view.getInt32(offset, true)
        offset += 4
    }
    return { jpeg: frame.slice(offset, offset + jpegLength), answer, audioMs }
}

export function decodeBase64(value: string): Uint8Array {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    const clean = value.replace(/[\r\n]/g, '').replace(/=+$/, '')
    if (clean.length % 4 === 1) throw new Error('The avatar picture could not be read.')
    const out: number[] = []
    let buffer = 0
    let bits = 0
    for (const char of clean) {
        const index = alphabet.indexOf(char)
        if (index < 0) throw new Error('The avatar picture could not be read.')
        buffer = (buffer << 6) | index
        bits += 6
        if (bits >= 8) {
            bits -= 8
            out.push((buffer >> bits) & 0xff)
        }
    }
    return Uint8Array.from(out)
}

export function hex(bytes: Uint8Array): string {
    let out = ''
    for (const byte of bytes) out += byte.toString(16).padStart(2, '0')
    return out
}

function decodeUtf8(bytes: Uint8Array): string {
    const codec = (globalThis as { TextDecoder?: new () => { decode(input?: Uint8Array): string } }).TextDecoder
    if (!codec) throw new Error('This host cannot read a text frame.')
    return new codec().decode(bytes)
}
