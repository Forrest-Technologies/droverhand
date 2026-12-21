import { useLayoutEffect, useRef, useState } from 'react'
import { AppState } from 'react-native'
import type { Request } from './client'
import type { Subscription } from './sandboxSessions'

type Phase = 'connecting' | 'open' | 'reconnecting' | 'closed' | 'hidden' | 'unavailable' | 'failed'

// A disconnect invalidates the session synchronously, including callbacks already in flight.
// Reconnect once as a viewer. Never retry a write, a takeover or a handback.
export function useSandboxSession<T, S extends { close(): void }>(
    request: Request, bot: string, open: (options: Subscription<T>) => Promise<S>,
    receive: (value: T) => void, clear: () => void,
) {
    const [phase, setPhase] = useState<Phase>('connecting')
    const [attempt, start] = useState(0)
    const current = useRef<S | undefined>(undefined)
    const callbacks = useRef({ receive, clear })
    callbacks.current = { receive, clear }
    const fail = useRef(() => {})
    useLayoutEffect(() => {
        let controller: AbortController | undefined
        let retry: ReturnType<typeof setTimeout> | undefined
        function detach() {
            const previous = controller
            controller = undefined
            clearTimeout(retry)
            const session = current.current
            current.current = undefined
            previous?.abort()
            session?.close()
            callbacks.current.clear()
        }
        function end(phase: Phase) {
            detach()
            setPhase(phase)
        }
        fail.current = () => end('failed')
        function connect(reconnecting = false) {
            const active = new AbortController()
            controller = active
            setPhase(reconnecting ? 'reconnecting' : 'connecting')
            function onClose(problem?: string) {
                if (controller !== active) return
                if (!current.current) return end(reconnecting ? 'failed' : 'unavailable')
                if (!problem || reconnecting) return end(problem ? 'failed' : 'closed')
                end('reconnecting')
                retry = setTimeout(() => connect(true), 1000)
            }
            void open({
                request, bot, signal: active.signal, onClose,
                receive(value) {
                    if (controller === active) callbacks.current.receive(value)
                },
            }).then(session => {
                if (controller !== active) return session.close()
                current.current = session
                setPhase('open')
            }, () => {
                if (controller === active) end(reconnecting ? 'failed' : 'unavailable')
            })
        }
        if (AppState.currentState === 'background' || AppState.currentState === 'inactive') end('hidden')
        else connect()
        const listener = AppState.addEventListener('change', state => {
            if (state !== 'active') end('hidden')
        })
        return () => {
            listener.remove()
            detach()
        }
    }, [request, bot, open, attempt])
    return { phase, current, fail: () => fail.current(), retry: () => start(value => value + 1) }
}
