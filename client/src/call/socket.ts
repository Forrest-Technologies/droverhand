import type { ConnectedSocket } from './ports.ts'

type BrowserSocket = {
    binaryType: string
    send(data: string | ArrayBuffer): void
    close(): void
    onopen: (() => void) | null
    onmessage: ((event: { data: unknown }) => void) | null
    onerror: (() => void) | null
    onclose: (() => void) | null
}

/**
 * A browser socket for a same-origin call. Cookies travel with the page.
 * A device host passes its own connect instead: the browser WebSocket cannot set an Authorization header,
 * and a native client must not send an Origin header.
 */
export function browserCallSocket(url: string): Promise<ConnectedSocket> {
    const Socket = (globalThis as unknown as { WebSocket?: new (address: string) => BrowserSocket }).WebSocket
    if (!Socket) return Promise.reject(new Error('This host has no WebSocket. Pass connect from the device session.'))
    return new Promise((resolve, reject) => {
        const ws = new Socket(url)
        ws.binaryType = 'arraybuffer'
        let opened = false
        let subscribed = false
        const pending: Array<string | Uint8Array> = []
        let closed = false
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
        ws.onopen = () => {
            opened = true
            resolve({
                send(payload) {
                    if (typeof payload === 'string') {
                        ws.send(payload)
                        return
                    }
                    ws.send(payload.buffer.slice(payload.byteOffset, payload.byteOffset + payload.byteLength) as ArrayBuffer)
                },
                close() {
                    ws.close()
                },
                subscribe(next) {
                    listener.message = next.message
                    listener.close = next.close
                    subscribed = true
                    if (closed) {
                        listener.close()
                        return
                    }
                    for (const item of pending.splice(0)) void listener.message(item)
                },
            })
        }
        ws.onerror = fail
        ws.onclose = () => {
            if (!opened) {
                fail()
                return
            }
            closed = true
            if (subscribed) listener.close()
        }
        ws.onmessage = (event) => {
            const data = normalize(event.data)
            if (!data) {
                if (subscribed) listener.close()
                else closed = true
                return
            }
            if (!subscribed) pending.push(data)
            else void listener.message(data)
        }
    })
}

function normalize(data: unknown): string | Uint8Array | null {
    if (typeof data === 'string') return data
    if (data instanceof Uint8Array) return data
    if (data instanceof ArrayBuffer) return new Uint8Array(data)
    return null
}
