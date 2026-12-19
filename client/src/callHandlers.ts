import type { AppleCallView } from './appleCall.ts'
import type { Session } from './session.ts'

/** Typed live-call actions for the shared transport. Screens poll `callStatus`. */
export const callActions = ['callStatus', 'startCall', 'muteCall', 'videoCall', 'endCall'] as const

export type CallAction = (typeof callActions)[number]

export type CallStatus = {
    available: boolean
    videoAvailable: boolean
    view: AppleCallView | null
}

export const unavailableCallStatus: CallStatus = {
    available: false,
    videoAvailable: false,
    view: null,
}

export type CallRuntime = {
    available(): boolean
    status(thread: string): CallStatus
    start(thread: string, video: boolean): Promise<CallStatus>
    mute(thread: string, muted: boolean): CallStatus
    video(thread: string, on: boolean): CallStatus
    end(thread: string): CallStatus
    close(): void
}

export type CallHostFactory = {
    create(session: Session): CallRuntime
}

export function isCallAction(action: string): action is CallAction {
    return (callActions as readonly string[]).includes(action)
}

export function unavailableCallRuntime(): CallRuntime {
    return {
        available: () => false,
        status: () => unavailableCallStatus,
        async start() {
            return unavailableCallStatus
        },
        mute: () => unavailableCallStatus,
        video: () => unavailableCallStatus,
        end: () => unavailableCallStatus,
        close() {},
    }
}
