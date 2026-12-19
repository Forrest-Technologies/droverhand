import type { ExpoPushState } from './push/index.ts'

/** Typed notification actions for the shared device transport. Screens are not wired yet. */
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
}

export function isPushAction(action: string): action is PushAction {
    return (pushActions as readonly string[]).includes(action)
}
