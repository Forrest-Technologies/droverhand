import type { NotificationState } from './pushHandlers.ts'

export const notificationActions = {
    notifications: 'Check again',
    enableNotifications: 'Turn on notifications',
    disableNotifications: 'Turn off notifications',
}
export type NotificationAction = keyof typeof notificationActions

export type NotificationPreference = {
    title: string
    detail: string
    action?: NotificationAction
    recheck?: boolean
    error?: boolean
}

export function notificationPreference(
    state: NotificationState,
    action: NotificationAction = 'notifications',
): NotificationPreference {
    if (state.status === 'signed-out') {
        return { title: 'Signed out', detail: 'Sign in again to manage notifications for your account.' }
    }
    if (state.status === 'unconfigured') {
        return {
            title: 'Unavailable in this app',
            detail: 'Use a version of the mobile app that supports push notifications.',
        }
    }

    if (state.status !== 'on' && state.status !== 'off') return notificationFailure(action)
    const on = state.status === 'on'
    if (state.permission === 'denied' || (on && state.permission === 'undetermined')) {
        return {
            title: on ? 'On, but blocked by this device' : 'Blocked by this device',
            detail: 'Allow notifications for DroverHand in your device settings, then check again.',
            action: on ? 'disableNotifications' : 'notifications',
            recheck: on,
        }
    }
    if (state.available === false || state.permission === 'unavailable') {
        return {
            title: 'Unavailable on this device',
            detail: on
                ? 'You can still turn off notifications for this account.'
                : 'Use a device that supports push notifications.',
            action: on ? 'disableNotifications' : undefined,
        }
    }
    if (state.available !== true || (state.permission !== 'granted' && state.permission !== 'undetermined')) {
        if (!on) return notificationFailure('notifications')
        return {
            title: 'On for this account',
            detail: 'Couldn’t check whether this device allows notifications.',
            action: 'disableNotifications',
            recheck: true,
        }
    }
    if (state.problem) return notificationFailure(action)
    if (on) {
        return {
            title: 'On for this account',
            detail: 'This device can receive alerts from all your spaces on this server. Alerts don’t include message text.',
            action: 'disableNotifications',
        }
    }
    return {
        title: 'Off for this account',
        detail: 'Get alerts on this device when a bot finishes or needs your input in any space on this server.',
        action: 'enableNotifications',
    }
}

export function notificationFailure(action: NotificationAction, reason?: unknown): NotificationPreference {
    const message = reason instanceof Error ? reason.message : ''
    if (message === 'Sign in again.' || message === 'Sign in before continuing.') {
        return notificationPreference({ status: 'signed-out', problem: null })
    }
    if (
        message === 'The session changed. Try again.' ||
        message === 'This request belongs to another account.' ||
        message === 'This request belongs to another space.'
    ) {
        return {
            title: 'Your session changed',
            detail: 'Check your account and space in Settings, then reopen Notifications.',
        }
    }
    if (action === 'enableNotifications' && message === 'This app cannot turn notifications on yet.') {
        return {
            title: 'Unavailable on this server',
            detail: 'Ask the server operator to enable mobile notifications before you try again.',
            action: 'notifications',
        }
    }
    return {
        title: {
            notifications: 'Couldn’t check notifications',
            enableNotifications: 'Couldn’t turn notifications on',
            disableNotifications: 'Couldn’t turn notifications off',
        }[action],
        detail:
            action === 'disableNotifications'
                ? 'Alerts may still arrive. Check your connection and try again.'
                : action === 'enableNotifications'
                  ? 'Check your connection and device permissions, then try again.'
                  : 'Check that this device allows notifications, then try again.',
        action: 'notifications',
        error: true,
    }
}
