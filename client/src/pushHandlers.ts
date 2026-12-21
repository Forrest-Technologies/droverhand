import type { ExpoPushState } from './push/index.ts'

/** Typed notification actions for the shared device and browser transports. */
export const pushActions = [
    'notifications',
    'enableNotifications',
    'disableNotifications',
    'syncNotifications',
    'rotateNotifications',
    'openNotification',
    'unifiedPushOptions',
    'enableUnifiedPush',
] as const

export type PushAction = (typeof pushActions)[number]

export type NotificationState = ExpoPushState & {
    available?: boolean
    permission?: string
}

export type UnifiedPushOptionsState = {
    distributors: { id: string; name: string }[]
    selected?: string
    problem?: string
}

export type NotificationOpen = {
    refreshInbox: boolean
    threads?: unknown
    /** Browser only: an authorized same-origin `/chats/{threadId}` path. Native taps omit this. */
    path?: string
}

/** Actions that may open the app. None of them send, grant, or expose content. */
const reviewActions = new Set(['open', 'review', 'reply', 'approve', 'deny', 'react'])

export function isPushAction(action: string): action is PushAction {
    return (pushActions as readonly string[]).includes(action)
}

/**
 * Notification actions are untrusted. A missing action is a tap. Dismiss and
 * unknown actions do nothing. Reply, approve, deny, and react only open the
 * signed-in app through `openNotification`.
 */
export function notificationTapOpens(action: unknown): boolean {
    if (action === undefined || action === null || action === '') return true
    return typeof action === 'string' && reviewActions.has(action)
}

export function notificationTapDismissed(action: unknown): boolean {
    return action === 'dismiss'
}
