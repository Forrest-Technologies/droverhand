// Registers the live sandbox screen on the signed-in session. A reset closes
// every open stream so a later account or space never inherits a socket.

import {
    createBrowserLiveScreenConnect,
    createNativeLiveScreenConnect,
    type LiveScreenSocketNative,
} from './liveScreenSocket.ts'
import { screenBotOf, type ScreenFrame, type ScreenInput } from './screenAccess.ts'
import {
    sandboxLiveScreen,
    type LiveScreenConnect,
    type SandboxLiveScreen,
} from './sandboxLiveScreen.ts'
import type { Session } from './session.ts'

export const sandboxLiveScreenActions = ['sandboxLiveScreen'] as const

export function createSandboxLiveScreen(
    session: Session,
    connect?: LiveScreenConnect,
    native?: LiveScreenSocketNative,
) {
    const open = new Set<SandboxLiveScreen>()
    session.onReset(() => {
        for (const live of open) live.close()
        open.clear()
    })

    return {
        async open(args: Record<string, unknown>): Promise<SandboxLiveScreen> {
            const bot = screenBotOf(args)
            if (typeof args.onFrame !== 'function' || typeof args.onClose !== 'function') {
                throw new Error('Open the screen before watching it.')
            }
            const account = typeof args.account === 'string' ? args.account : (session.person?.email ?? '')
            const space = typeof args.space === 'string' ? args.space : (session.spaceId ?? '')
            const signal = args.signal instanceof AbortSignal ? args.signal : undefined
            const live = await sandboxLiveScreen({
                account,
                space,
                bot,
                onFrame: args.onFrame as (frame: ScreenFrame) => void,
                onClose: args.onClose as (problem?: string) => void,
                signal,
                session,
                connect: connect ?? defaultConnect(session, native),
            })
            const held: SandboxLiveScreen = {
                takeControl: () => live.takeControl(),
                releaseControl: () => live.releaseControl(),
                input: (event: ScreenInput | Record<string, unknown>) => live.input(event),
                close() {
                    open.delete(held)
                    live.close()
                },
            }
            open.add(held)
            return held
        },
    }
}

function defaultConnect(session: Session, native?: LiveScreenSocketNative): LiveScreenConnect {
    return async (url, headers) => {
        const origin = session.origin
        if (!origin) throw new Error('Choose a server first.')
        if (session.mode === 'browser') return createBrowserLiveScreenConnect(origin)(url, headers)
        return createNativeLiveScreenConnect(native, origin)(url, headers)
    }
}
