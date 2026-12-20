import type { ConnectedSocket } from './ports.ts'

export type BrowserWebSocketLike = {
    binaryType: string
    send(data: string | ArrayBuffer): void
    close(): void
    onopen: (() => void) | null
    onmessage: ((event: { data: unknown }) => void) | null
    onerror: (() => void) | null
    onclose: (() => void) | null
}

export type BrowserWebSocketConstructor = new (address: string) => BrowserWebSocketLike

/**
 * A browser socket for a same-origin call. Cookies travel with the page.
 * A device host passes its own connect instead: the browser WebSocket cannot set an Authorization header,
 * and a native client must not send an Origin header.
 */
export function browserCallSocket(
    url: string,
    webSocket?: BrowserWebSocketConstructor,
): Promise<ConnectedSocket> {
    const Socket = webSocket ?? (globalThis as unknown as { WebSocket?: BrowserWebSocketConstructor }).WebSocket
    if (!Socket) return Promise.reject(new Error('This host has no WebSocket. Pass connect from the device session.'))
    return new Promise((resolve, reject) => {
        let ws: BrowserWebSocketLike
        try {
            ws = new Socket(url)
        } catch {
            reject(new Error('The call could not be connected. Try again.'))
            return
        }
        ws.binaryType = 'arraybuffer'
        let opened = false
        let subscribed = false
        let closed = false
        let notifiedClose = false
        let inFlight: Promise<void> | null = null
        const closeEvent = Symbol('close')
        const pending: Array<string | Uint8Array | typeof closeEvent> = []
        const listener: {
            message: (data: string | Uint8Array) => void | Promise<void>
            close: () => void
        } = {
            message: () => {},
            close: () => {},
        }

        const fail = () => {
            if (opened) return
            reject(new Error('The call could not be connected. Try again.'))
        }

        const notifyClose = () => {
            if (notifiedClose) return
            notifiedClose = true
            listener.close()
        }

        const drain = () => {
            inFlight = null
            while (!inFlight && pending.length > 0) {
                const next = pending.shift()
                if (next !== undefined) deliver(next)
            }
        }

        const deliver = (item: string | Uint8Array | typeof closeEvent) => {
            if (!subscribed || inFlight) {
                pending.push(item)
                return
            }
            if (item === closeEvent) {
                notifyClose()
                return
            }
            const result = listener.message(item)
            if (result && typeof (result as Promise<void>).then === 'function') {
                inFlight = Promise.resolve(result).then(drain, drain)
            }
        }

        const closeLocal = () => {
            if (closed) return
            closed = true
            try {
                ws.close()
            } catch {
                // Closing an already closed socket is a no-op.
            }
            deliver(closeEvent)
        }

        ws.onopen = () => {
            opened = true
            resolve({
                send(payload) {
                    if (closed) return
                    try {
                        if (typeof payload === 'string') {
                            ws.send(payload)
                            return
                        }
                        ws.send(
                            payload.buffer.slice(payload.byteOffset, payload.byteOffset + payload.byteLength) as ArrayBuffer,
                        )
                    } catch {
                        closeLocal()
                    }
                },
                close() {
                    closeLocal()
                },
                subscribe(next) {
                    listener.message = next.message
                    listener.close = next.close
                    subscribed = true
                    while (!inFlight && pending.length > 0) {
                        const item = pending.shift()
                        if (item !== undefined) deliver(item)
                    }
                    if (closed && !inFlight && pending.length === 0) notifyClose()
                },
            })
        }
        ws.onerror = fail
        ws.onclose = () => {
            if (!opened) {
                fail()
                return
            }
            if (closed) return
            closed = true
            deliver(closeEvent)
        }
        ws.onmessage = (event) => {
            if (closed) return
            const data = normalize(event.data)
            if (!data) {
                closeLocal()
                return
            }
            deliver(data)
        }
    })
}

function normalize(data: unknown): string | Uint8Array | null {
    if (typeof data === 'string') return data
    if (data instanceof Uint8Array) return data
    if (data instanceof ArrayBuffer) return new Uint8Array(data)
    return null
}
