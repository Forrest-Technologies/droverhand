// Browser Web Audio microphone and playback ports for one live voice call.
// Runs under backend/drover/http.py's CSP (`script-src 'self' 'wasm-unsafe-eval'`,
// `connect-src 'self'`) without blob: scripts, data: media, or dynamic evaluation.

import { createBrowserAvatar, type BrowserAvatarPort } from './browserAvatar.ts'
import { limits } from './frames.ts'
import type { CaptureAvailability, MicrophonePort, SpeakerPort } from './ports.ts'

const defaultCaptureBufferSize = 2048

export type BrowserMediaTrack = {
    stop(): void
    getSettings?(): { echoCancellation?: boolean }
}

export type BrowserMediaStream = {
    getTracks(): BrowserMediaTrack[]
}

export type BrowserAudioBuffer = {
    getChannelData(channel: number): Float32Array
}

export type BrowserAudioNode = {
    connect(destination: unknown): void
    disconnect(): void
}

export type BrowserAudioBufferSourceNode = BrowserAudioNode & {
    buffer: BrowserAudioBuffer | null
    onended: (() => void) | null
    start(when?: number): void
    stop(when?: number): void
}

export type BrowserGainNode = BrowserAudioNode & {
    gain: { value: number }
}

export type BrowserAudioProcessEvent = {
    inputBuffer: { getChannelData(channel: number): Float32Array }
    outputBuffer?: { getChannelData(channel: number): Float32Array }
}

export type BrowserScriptProcessorNode = BrowserAudioNode & {
    onaudioprocess: ((event: BrowserAudioProcessEvent) => void) | null
}

export type BrowserAudioContext = {
    readonly sampleRate: number
    readonly currentTime: number
    readonly state?: string
    readonly destination: unknown
    resume?(): Promise<void> | void
    close(): Promise<void> | void
    createBuffer(channels: number, length: number, sampleRate: number): BrowserAudioBuffer
    createBufferSource(): BrowserAudioBufferSourceNode
    createMediaStreamSource(stream: BrowserMediaStream): BrowserAudioNode
    createScriptProcessor(
        bufferSize: number,
        inputChannels: number,
        outputChannels: number,
    ): BrowserScriptProcessorNode
    createGain?(): BrowserGainNode
}

export type BrowserMicrophoneConstraints = {
    audio: {
        channelCount: number
        echoCancellation: boolean
        noiseSuppression: boolean
        autoGainControl: boolean
    }
}

export type BrowserAudioHost = {
    getUserMedia?: (constraints: BrowserMicrophoneConstraints) => Promise<BrowserMediaStream>
    createAudioContext?: (options?: { sampleRate?: number }) => BrowserAudioContext
    /** Browser getUserMedia requests echo cancellation by default. */
    cancelsEcho?: boolean
    reducedMotion?: boolean
    narrow?: boolean
    captureBufferSize?: number
    offersVideo?: boolean
    policyAllowsAvatar?: boolean
}

export type { BrowserAvatarPort }

export type BrowserCallPorts = {
    microphone: MicrophonePort
    speaker: SpeakerPort
    avatar: BrowserAvatarPort
    close(): void
}

type ScheduledSegment = {
    source: BrowserAudioBufferSourceNode
    startTime: number
    endTime: number
}

/** True when this page has Web Audio and MediaDevices microphone capture. Does not prompt. */
export function browserAudioAvailable(host: BrowserAudioHost = {}): boolean {
    return Boolean((host.getUserMedia ?? defaultGetUserMedia()) && (host.createAudioContext ?? defaultAudioContext()))
}

/**
 * Builds the three host ports for one browser voice call.
 * Neither getUserMedia nor AudioContext is opened until the shared call session asks for them.
 * Live faces stay withheld unless the caller passes `offersVideo` and `policyAllowsAvatar`.
 */
export function createBrowserCallPorts(host: BrowserAudioHost = {}): BrowserCallPorts {
    const microphone = createBrowserMicrophone(host)
    const speaker = createBrowserSpeaker(host)
    const avatar = createBrowserAvatar({
        reducedMotion: host.reducedMotion ?? defaultReducedMotion(),
        narrow: host.narrow ?? defaultNarrow(),
        offersVideo: host.offersVideo === true,
        policyAllowsAvatar: host.policyAllowsAvatar === true,
        playedMs: () => speaker.playedMs(),
    })
    const flushSpeaker = speaker.flush.bind(speaker)
    speaker.flush = () => {
        flushSpeaker()
        avatar.dropPending()
    }
    return {
        microphone,
        speaker,
        avatar,
        close() {
            microphone.close()
            speaker.close()
            avatar.close()
        },
    }
}

/** Maps a getUserMedia rejection onto the shared voice contract's capture states. */
export function classifyMediaError(error: unknown): CaptureAvailability {
    const name =
        error && typeof error === 'object' && typeof (error as { name?: unknown }).name === 'string'
            ? (error as { name: string }).name
            : ''
    if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError') {
        return 'permission'
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        return 'missing'
    }
    return 'failed'
}

/**
 * Decodes little-endian 16-bit mono PCM into Web Audio Float32 samples in [-1, 1].
 * Preserves a trailing odd byte so a split sample across frames is not dropped.
 */
export function pcm16ToFloat32(
    pcm: Uint8Array,
    carryByte: number | null = null,
): { samples: Float32Array; remainder: number | null } {
    const hasCarry = carryByte !== null
    const totalBytes = pcm.byteLength + (hasCarry ? 1 : 0)
    if (totalBytes < limits.bytesPerSample) {
        return {
            samples: new Float32Array(0),
            remainder: hasCarry ? carryByte : pcm.byteLength === 1 ? pcm[0] : null,
        }
    }
    const sampleCount = Math.floor(totalBytes / limits.bytesPerSample)
    const usableBytes = sampleCount * limits.bytesPerSample
    const remainder = totalBytes > usableBytes ? pcm[pcm.byteLength - 1] : null
    const samples = new Float32Array(sampleCount)

    if (!hasCarry) {
        const view = new DataView(pcm.buffer, pcm.byteOffset, usableBytes)
        for (let i = 0; i < sampleCount; i += 1) {
            samples[i] = view.getInt16(i * 2, true) / 32768
        }
        return { samples, remainder }
    }

    const joined = new Uint8Array(usableBytes)
    joined[0] = carryByte
    joined.set(pcm.subarray(0, usableBytes - 1), 1)
    const view = new DataView(joined.buffer, joined.byteOffset, usableBytes)
    for (let i = 0; i < sampleCount; i += 1) {
        samples[i] = view.getInt16(i * 2, true) / 32768
    }
    return { samples, remainder }
}

/**
 * Stateful linear resampler from a Web Audio context rate to 24 kHz mono PCM16 LE.
 * Keeps fractional phase across callbacks so non-integer ratios (e.g. 44.1 kHz) stay click-free.
 */
export function createPcmResampler(
    inputRate: number,
    outputRate: number = limits.sampleRate,
): { push(input: Float32Array): Uint8Array; reset(): void } {
    const safeInputRate = Number.isFinite(inputRate) && inputRate > 0 ? inputRate : outputRate
    const ratio = safeInputRate / outputRate
    let position = 0
    let previous = 0

    return {
        push(input: Float32Array): Uint8Array {
            if (input.length === 0) return new Uint8Array(0)
            if (safeInputRate === outputRate) {
                return encodeFloat32Pcm16(input)
            }
            const out: number[] = []
            while (position < input.length - 1) {
                const index = Math.floor(position)
                const fraction = position - index
                const left = index < 0 ? previous : input[index]
                const right = input[index + 1]
                out.push(left + (right - left) * fraction)
                position += ratio
            }
            previous = input[input.length - 1]
            position -= input.length
            return encodeFloat32Pcm16(out)
        },
        reset() {
            position = 0
            previous = 0
        },
    }
}

export function createBrowserMicrophone(host: BrowserAudioHost = {}): MicrophonePort {
    const getUserMedia = host.getUserMedia ?? defaultGetUserMedia()
    const createContext = host.createAudioContext ?? defaultAudioContext()
    let current: CaptureAvailability = !getUserMedia ? 'missing' : !createContext ? 'failed' : 'ok'
    let opened = false
    let openToken = 0
    let stream: BrowserMediaStream | null = null
    let context: BrowserAudioContext | null = null
    let source: BrowserAudioNode | null = null
    let processor: BrowserScriptProcessorNode | null = null
    let sink: BrowserGainNode | null = null

    const teardown = () => {
        opened = false
        if (processor) {
            processor.onaudioprocess = null
            disconnectNode(processor)
            processor = null
        }
        if (source) {
            disconnectNode(source)
            source = null
        }
        if (sink) {
            disconnectNode(sink)
            sink = null
        }
        if (stream) {
            stopTracks(stream)
            stream = null
        }
        if (context) {
            closeContext(context)
            context = null
        }
    }

    return {
        get availability() {
            return current
        },
        async open(onPcm) {
            if (current !== 'ok') return current
            if (!getUserMedia) {
                current = 'missing'
                return 'missing'
            }
            if (!createContext) {
                current = 'failed'
                return 'failed'
            }
            const token = ++openToken
            teardown()
            let captured: BrowserMediaStream
            try {
                captured = await getUserMedia({
                    audio: {
                        channelCount: limits.channels,
                        echoCancellation: true,
                        noiseSuppression: true,
                        autoGainControl: true,
                    },
                })
            } catch (error) {
                const mapped = classifyMediaError(error)
                current = mapped
                return mapped
            }
            if (token !== openToken) {
                stopTracks(captured)
                return 'failed'
            }
            try {
                const audioContext = createContext({ sampleRate: limits.sampleRate })
                if (token !== openToken) {
                    stopTracks(captured)
                    closeContext(audioContext)
                    return 'failed'
                }
                const rate =
                    Number.isFinite(audioContext.sampleRate) && audioContext.sampleRate > 0
                        ? audioContext.sampleRate
                        : limits.sampleRate
                const resampler = createPcmResampler(rate, limits.sampleRate)
                const mediaSource = audioContext.createMediaStreamSource(captured)
                const bufferSize = host.captureBufferSize ?? defaultCaptureBufferSize
                const scriptNode = audioContext.createScriptProcessor(bufferSize, 1, 1)
                const zeroGain = audioContext.createGain ? audioContext.createGain() : null
                if (zeroGain) zeroGain.gain.value = 0

                stream = captured
                context = audioContext
                source = mediaSource
                processor = scriptNode
                sink = zeroGain
                opened = true

                scriptNode.onaudioprocess = (event) => {
                    if (!opened || token !== openToken) return
                    const output = event.outputBuffer?.getChannelData(0)
                    if (output) output.fill(0)
                    const input = event.inputBuffer.getChannelData(0)
                    if (!input || input.length === 0) return
                    const pcm = resampler.push(input)
                    if (pcm.byteLength === 0) return
                    for (const chunk of splitAudioFrames(pcm)) {
                        if (!opened || token !== openToken) break
                        onPcm(chunk)
                    }
                }

                mediaSource.connect(scriptNode)
                if (zeroGain) {
                    scriptNode.connect(zeroGain)
                    zeroGain.connect(audioContext.destination)
                } else {
                    scriptNode.connect(audioContext.destination)
                }
                resumeContext(audioContext)
                return
            } catch {
                stopTracks(captured)
                teardown()
                current = 'failed'
                return 'failed'
            }
        },
        close() {
            openToken += 1
            teardown()
        },
    }
}

export function createBrowserSpeaker(host: BrowserAudioHost = {}): SpeakerPort {
    const createContext = host.createAudioContext ?? defaultAudioContext()
    let context: BrowserAudioContext | null = null
    let opened = false
    let nextStartTime = 0
    let settledPlayedSec = 0
    let carryByte: number | null = null
    const scheduled: ScheduledSegment[] = []

    const settleEnded = (entry: ScheduledSegment) => {
        const index = scheduled.indexOf(entry)
        if (index < 0) return
        scheduled.splice(index, 1)
        settledPlayedSec += Math.max(0, entry.endTime - entry.startTime)
        disconnectNode(entry.source)
    }

    const pruneFinished = (now: number) => {
        for (let i = scheduled.length - 1; i >= 0; i -= 1) {
            const entry = scheduled[i]
            if (now >= entry.endTime) {
                scheduled.splice(i, 1)
                entry.source.onended = null
                settledPlayedSec += Math.max(0, entry.endTime - entry.startTime)
                disconnectNode(entry.source)
            }
        }
    }

    const flushScheduled = () => {
        const now = context ? currentTimeOf(context) : 0
        for (const entry of scheduled.splice(0)) {
            settledPlayedSec += playedOf(entry, now)
            stopSource(entry.source)
        }
        nextStartTime = 0
        carryByte = null
    }

    return {
        cancelsEcho: host.cancelsEcho !== false,
        open() {
            if (opened) return
            if (!createContext) throw new Error('Web Audio is unavailable on this page.')
            context = createContext({ sampleRate: limits.sampleRate })
            opened = true
            resumeContext(context)
        },
        enqueue(pcm) {
            if (!opened || !context || pcm.byteLength === 0) return
            if (context.state === 'suspended') resumeContext(context)
            const decoded = pcm16ToFloat32(pcm, carryByte)
            carryByte = decoded.remainder
            if (decoded.samples.length === 0) return
            const now = currentTimeOf(context)
            pruneFinished(now)
            const buffer = context.createBuffer(limits.channels, decoded.samples.length, limits.sampleRate)
            buffer.getChannelData(0).set(decoded.samples)
            const source = context.createBufferSource()
            source.buffer = buffer
            source.connect(context.destination)
            const startTime = Math.max(now, nextStartTime)
            const duration = decoded.samples.length / limits.sampleRate
            const endTime = startTime + duration
            nextStartTime = endTime
            const entry: ScheduledSegment = { source, startTime, endTime }
            scheduled.push(entry)
            source.onended = () => settleEnded(entry)
            source.start(startTime)
        },
        flush() {
            flushScheduled()
        },
        playedMs() {
            const now = context ? currentTimeOf(context) : 0
            let total = settledPlayedSec
            for (const entry of scheduled) {
                total += playedOf(entry, now)
            }
            return Math.max(0, Math.round(total * 1000))
        },
        close() {
            if (!opened && !context) return
            flushScheduled()
            opened = false
            if (context) {
                closeContext(context)
                context = null
            }
        },
    }
}

export { createBrowserAvatar, subscribeBrowserAvatar } from './browserAvatar.ts'

function encodeFloat32Pcm16(samples: ArrayLike<number>): Uint8Array {
    const out = new Uint8Array(samples.length * limits.bytesPerSample)
    const view = new DataView(out.buffer, out.byteOffset, out.byteLength)
    for (let i = 0; i < samples.length; i += 1) {
        const raw = samples[i]
        const clamped = Number.isFinite(raw) ? Math.max(-1, Math.min(1, raw)) : 0
        const int16 = clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767)
        view.setInt16(i * 2, Math.max(-32768, Math.min(32767, int16)), true)
    }
    return out
}

function splitAudioFrames(pcm: Uint8Array): Uint8Array[] {
    if (pcm.byteLength <= limits.maxAudioFrameBytes) return [pcm]
    const maxBytes = limits.maxAudioFrameBytes - (limits.maxAudioFrameBytes % limits.bytesPerSample)
    const chunks: Uint8Array[] = []
    for (let offset = 0; offset < pcm.byteLength; offset += maxBytes) {
        chunks.push(pcm.slice(offset, Math.min(offset + maxBytes, pcm.byteLength)))
    }
    return chunks
}

function playedOf(entry: ScheduledSegment, now: number): number {
    if (now <= entry.startTime) return 0
    if (now >= entry.endTime) return Math.max(0, entry.endTime - entry.startTime)
    return now - entry.startTime
}

function currentTimeOf(context: BrowserAudioContext): number {
    return Number.isFinite(context.currentTime) && context.currentTime > 0 ? context.currentTime : 0
}

function stopSource(source: BrowserAudioBufferSourceNode) {
    source.onended = null
    try {
        source.stop()
    } catch {
        // Stopping a source that already ended is a no-op.
    }
    disconnectNode(source)
}

function disconnectNode(node: BrowserAudioNode) {
    try {
        node.disconnect()
    } catch {
        // Already disconnected.
    }
}

export function stopTracks(stream: BrowserMediaStream) {
    try {
        for (const track of stream.getTracks()) {
            try {
                track.stop()
            } catch {
                // Ignore a track that already ended.
            }
        }
    } catch {
        // Ignore stream cleanup failures.
    }
}

function resumeContext(context: BrowserAudioContext) {
    // Do not await resume: a browser that withholds audio autoplay leaves silence instead of hanging the call.
    try {
        void Promise.resolve(context.resume?.()).catch(() => {})
    } catch {
        // Ignore synchronous resume errors.
    }
}

function closeContext(context: BrowserAudioContext) {
    try {
        void Promise.resolve(context.close()).catch(() => {})
    } catch {
        // Closing an already closed context is a no-op.
    }
}

export function defaultGetUserMedia(): BrowserAudioHost['getUserMedia'] | undefined {
    const mediaDevices = (
        globalThis as {
            navigator?: {
                mediaDevices?: {
                    getUserMedia?: (constraints: BrowserMicrophoneConstraints) => Promise<BrowserMediaStream>
                }
            }
        }
    ).navigator?.mediaDevices
    if (typeof mediaDevices?.getUserMedia !== 'function') return undefined
    return (constraints) => mediaDevices.getUserMedia!(constraints)
}

type AudioContextCtor = new (options?: { sampleRate?: number }) => BrowserAudioContext

export function defaultAudioContext(): BrowserAudioHost['createAudioContext'] | undefined {
    const host = globalThis as {
        AudioContext?: AudioContextCtor
        webkitAudioContext?: AudioContextCtor
    }
    const Ctor = host.AudioContext ?? host.webkitAudioContext
    if (typeof Ctor !== 'function') return undefined
    return (options) => {
        try {
            return new Ctor(options)
        } catch {
            return new Ctor()
        }
    }
}

function defaultReducedMotion(): boolean {
    try {
        const matchMedia = (globalThis as { matchMedia?: (query: string) => { matches?: boolean } }).matchMedia
        return matchMedia?.('(prefers-reduced-motion: reduce)')?.matches === true
    } catch {
        return false
    }
}

function defaultNarrow(): boolean {
    const width = (globalThis as { innerWidth?: unknown }).innerWidth
    return typeof width === 'number' && Number.isFinite(width) && width <= 640
}
