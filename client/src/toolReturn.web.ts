// A callback is only a hint to re-read the signed-in person's state from the API.
export function listenForToolReturn(connection: string, receive: () => void) {
    const host = globalThis as {
        BroadcastChannel?: new (name: string) => { onmessage?: () => void; close(): void }
    }
    if (!host.BroadcastChannel) return () => {}
    const channel = new host.BroadcastChannel('tool-sign-in:' + connection)
    channel.onmessage = () => receive()
    return () => channel.close()
}

export { openExternal as openToolSignIn } from './bridge'
