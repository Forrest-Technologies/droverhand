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
// Scrolling comes faster than a sandbox answers, and more of it is of no use once this much waits.
const maxScrolls = 8
export function screenQueue(session: ScreenSession, failed: () => void) {
    let active = true
    let releasing = false
    let pending = 0
    let long = 0
    let cut = false
    let tail = Promise.resolve()
    function stop() {
        if (!active) return
        active = false
        failed()
    }
    return {
        /**
         * Events sent together are one long text and count once. Until it is entered, more than the queue
         * holds is refused with false instead of ending the session. Scrolling that can't keep up is left out.
         */
        send(...events: ScreenInput[]) {
            if (!active || releasing) return true
            if (events[0]?.kind === 'scroll' && (long || pending >= maxScrolls)) return true
            if (pending >= maxPending) {
                if (long) return false
                stop()
                return true
            }
            const text = events.length > 1
            if (text) long++
            pending++
            tail = tail.then(async () => {
                for (const event of events) {
                    // Nothing may follow half a text, such as the key that would run it.
                    if (releasing && text) cut = true
                    if (active && !cut) await session.input(event)
                }
                pending--
                if (text) long--
            }).catch(stop)
            return true
        },
        /** Whether handing back ended a long text early. */
        wasCut: () => cut,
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
