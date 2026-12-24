// React Native 0.85 supplies an AbortController without reasons or timeouts. The shared client
// relies on both, so the Windows entry installs these before any request can start.

type Listener = ((event: { type: 'abort'; target: Signal }) => void) | { handleEvent(event: { type: 'abort'; target: Signal }): void }

function named(name: string, message: string): Error {
    const error = new Error(message)
    error.name = name
    return error
}

class Signal {
    aborted = false
    reason: unknown = undefined
    onabort: Listener | null = null
    private listeners = new Map<Listener, boolean>()

    addEventListener(type: string, listener: Listener | null, options?: boolean | { once?: boolean }) {
        if (type !== 'abort' || !listener || this.listeners.has(listener)) return
        this.listeners.set(listener, typeof options === 'object' && options.once === true)
    }

    removeEventListener(type: string, listener: Listener | null) {
        if (type === 'abort' && listener) this.listeners.delete(listener)
    }

    throwIfAborted() {
        if (this.aborted) throw this.reason
    }

    static abort(reason?: unknown) {
        const signal = new Signal()
        stop(signal, reason)
        return signal
    }

    static timeout(ms: number) {
        const signal = new Signal()
        setTimeout(() => stop(signal, named('TimeoutError', 'The operation timed out.')), ms)
        return signal
    }

    static notify(signal: Signal) {
        const event = { type: 'abort' as const, target: signal }
        const waiting = [...signal.listeners]
        for (const [listener, once] of waiting) if (once) signal.listeners.delete(listener)
        for (const listener of [signal.onabort, ...waiting.map(([listener]) => listener)]) {
            if (!listener) continue
            // One failing listener must not keep the others from releasing their work.
            try {
                if (typeof listener === 'function') listener.call(signal, event)
                else listener.handleEvent(event)
            } catch (error) {
                setTimeout(() => { throw error }, 0)
            }
        }
    }
}

function stop(signal: Signal, reason: unknown) {
    if (signal.aborted) return
    signal.aborted = true
    signal.reason = reason === undefined ? named('AbortError', 'The operation was aborted.') : reason
    Signal.notify(signal)
}

class Controller {
    readonly signal = new Signal()

    abort(reason?: unknown) {
        stop(this.signal, reason)
    }
}

export function installAbort(target: object = globalThis) {
    for (const [name, value] of Object.entries({ AbortController: Controller, AbortSignal: Signal })) {
        Object.defineProperty(target, name, { value, configurable: true, writable: true })
    }
}

/** Streaming UTF-8 decoding for an engine without TextDecoder. Bad input becomes U+FFFD unless `fatal`. */
export class Utf8Decoder {
    private held: number[] = []
    private started = false
    private readonly fatal: boolean

    constructor(label = 'utf-8', options: { fatal?: boolean } = {}) {
        if (!/^utf-?8$/i.test(label)) throw new RangeError('Only UTF-8 is supported.')
        this.fatal = options.fatal === true
    }

    decode(input?: Uint8Array, options: { stream?: boolean } = {}): string {
        const bytes = this.held.length ? [...this.held, ...(input ?? [])] : input ?? []
        this.held = []
        let out = ''
        let index = 0
        while (index < bytes.length) {
            const lead = bytes[index]!
            const size = lead < 0x80 ? 1 : lead >= 0xc2 && lead < 0xe0 ? 2 : lead >= 0xe0 && lead < 0xf0 ? 3 : lead >= 0xf0 && lead < 0xf5 ? 4 : 0
            let point = size === 1 ? lead : lead & (0x7f >> size)
            let read = 1
            while (read < size && index + read < bytes.length && follows(lead, read, bytes[index + read]!)) {
                point = (point << 6) | (bytes[index + read]! & 0x3f)
                read += 1
            }
            if (size && read < size && index + read === bytes.length && options.stream) {
                this.held = Array.from(bytes.slice(index))
                break
            }
            if (!size || read < size) {
                if (this.fatal) throw new TypeError('The text is not valid UTF-8.')
                point = 0xfffd
            }
            if (point !== 0xfeff || this.started) out += String.fromCodePoint(point)
            this.started = true
            index += read
        }
        if (!options.stream) this.started = false
        return out
    }
}

/** Refuses overlong forms, surrogates and values past U+10FFFF at the second byte. */
function follows(lead: number, position: number, byte: number) {
    const low = position === 1 && lead === 0xe0 ? 0xa0 : position === 1 && lead === 0xf0 ? 0x90 : 0x80
    const high = position === 1 && lead === 0xed ? 0x9f : position === 1 && lead === 0xf4 ? 0x8f : 0xbf
    return byte >= low && byte <= high
}

export function installTextDecoder(target: { TextDecoder?: unknown } = globalThis as { TextDecoder?: unknown }) {
    target.TextDecoder ??= Utf8Decoder
}
