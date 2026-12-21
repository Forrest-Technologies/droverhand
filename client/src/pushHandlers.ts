import type { ExpoPushState } from './push/index.ts'

/** Typed notification actions for the shared device and browser transports. */
export const pushActions = [
    'notifications',
    'enableNotifications',
    'disableNotifications',
    'syncNotifications',
    'rotateNotifications',
    'openNotification',
] as const

export type PushAction = (typeof pushActions)[number]

export type NotificationState = ExpoPushState & {
    available?: boolean
    permission?: string
}

export type NotificationOpen = {
    refreshInbox: boolean
    threads?: unknown
    /** Browser only: an authorized same-origin `/chats/{threadId}` path. Native taps omit this. */
    path?: string
}

export function isPushAction(action: string): action is PushAction {
    return (pushActions as readonly string[]).includes(action)
}
