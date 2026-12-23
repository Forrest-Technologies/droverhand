// Scope comes from the workspace Request. Only the transport talks to a provider or server.
import type { Request } from './client'
import type { ScreenFrame, ScreenInput } from './screenAccess'

export type TerminalSession = {
    write(text: string): void
    resize(columns: number, rows: number): void
    close(): void
}
export type ScreenSession = {
    takeControl(): Promise<void>
    releaseControl(): Promise<void>
    input(event: ScreenInput): Promise<void>
    close(): void
}

export type Subscription<T> = {
    request: Request
    bot: string
    signal: AbortSignal
    receive: (value: T) => void
    onClose: (problem?: string) => void
}

export async function openTerminal({ request, bot, signal, receive, onClose }: Subscription<string>) {
    return request<TerminalSession>('sandboxTerminal', { bot, onData: receive, onClose, signal })
}

export async function openScreen({ request, bot, signal, receive, onClose }: Subscription<ScreenFrame>) {
    return request<ScreenSession>('sandboxLiveScreen', { bot, onFrame: receive, onClose, signal })
}

// One queue per confirmed grant. Never replay a pending gesture into the next grant.
const maxPending = 64
export function screenQueue(session: ScreenSession, failed: () => void) {
    let active = true
    let releasing = false
    let pending = 0
    let tail = Promise.resolve()
    function stop() {
        if (!active) return
        active = false
        failed()
    }
    return {
        /** Events sent together count once, so typing goes on while a long text is entered. */
        send(...events: ScreenInput[]) {
            if (!active || releasing) return
            if (pending >= maxPending) return stop()
            pending++
            tail = tail.then(async () => {
                for (const event of events) if (active) await session.input(event)
                pending--
            }).catch(stop)
        },
        cancel() { active = false },
        async release() {
            if (releasing) return false
            releasing = true
            await tail
            if (!active) return false
            active = false
            await session.releaseControl()
            return true
        },
    }
}
