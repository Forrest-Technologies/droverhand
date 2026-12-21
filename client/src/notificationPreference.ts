import type { NotificationState } from './pushHandlers.ts'

export const notificationActions = {
    notifications: 'Check again',
    enableNotifications: 'Turn on notifications',
    disableNotifications: 'Turn off notifications',
}
export type NotificationAction = keyof typeof notificationActions
type Host = 'device' | 'web'

export type NotificationPreference = {
    title: string
    detail: string
    note?: string
    action?: NotificationAction
    recheck?: boolean
    error?: boolean
}

const webUnavailable: NotificationPreference = {
    title: 'Unavailable on this server',
    detail: 'Ask the server operator to set up web notifications, then check again.',
    action: 'notifications',
}

export function notificationPreference(
    state: NotificationState,
    action: NotificationAction = 'notifications',
    host: Host = 'device',
): NotificationPreference {
    const web = host === 'web'
    if (state.status === 'signed-out') {
        return { title: 'Signed out', detail: 'Sign in again to manage notifications for your account.' }
    }
    if (state.status === 'unconfigured') {
        if (web) return webUnavailable
        return {
            title: 'Unavailable in this app',
            detail: 'Use a version of the mobile app that supports push notifications.',
        }
    }

    const failed = () => notificationFailure(action, undefined, host)
    if (state.status !== 'on' && state.status !== 'off') return failed()
    const on = state.status === 'on'
    if (web && action === 'disableNotifications') {
        if (on || state.problem) return failed()
        if (state.permission === 'denied') {
            return {
                title: 'Off in this browser',
                detail: 'To turn alerts back on, allow notifications in your browser’s site settings, then check again.',
                action: 'notifications',
            }
        }
    }
    if (state.permission === 'denied' || (on && state.permission === 'undetermined')) {
        return {
            title: (on ? 'On, but blocked by this ' : 'Blocked by this ') + (web ? 'browser' : 'device'),
            detail: web
                ? 'Allow notifications in your browser’s site settings, then check again.'
                : 'Allow notifications for DroverHand in your device settings, then check again.',
            action: on ? 'disableNotifications' : 'notifications',
            recheck: on,
        }
    }
    if (state.available === false || state.permission === 'unavailable') {
        return {
            title: web ? 'Not supported in this browser' : 'Unavailable on this device',
            detail: on
                ? 'You can still turn off notifications for this account.'
                : web
                  ? 'Open this site over HTTPS in a browser that supports web notifications.'
                  : 'Use a device that supports push notifications.',
            action: on ? 'disableNotifications' : undefined,
        }
    }
    if (state.available !== true || (state.permission !== 'granted' && state.permission !== 'undetermined')) {
        if (!on) return notificationFailure('notifications', undefined, host)
        return {
            title: 'On for this account',
            detail: web
                ? 'Couldn’t check whether this browser allows notifications.'
                : 'Couldn’t check whether this device allows notifications.',
            action: 'disableNotifications',
            recheck: true,
        }
    }
    if (state.problem) return failed()
    if (web) {
        return {
            title: on ? 'On in this browser' : 'Off in this browser',
            detail: on
                ? 'Alerts are on for your account across all spaces on this server.'
                : 'Get alerts when a bot finishes, fails or needs approval in any space on this server.',
            note: on
                ? 'To mute a single bot, choose Notifications on its card in Crew.'
                : (state.permission === 'undetermined' ? 'Your browser may ask for permission. ' : '') +
                  'The push service receives no message text.',
            action: on ? 'disableNotifications' : 'enableNotifications',
        }
    }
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
        note: 'The push service receives a device identifier and an alert without message text.',
        action: 'enableNotifications',
    }
}

export function notificationFailure(
    action: NotificationAction,
    reason?: unknown,
    host: Host = 'device',
): NotificationPreference {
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
        if (host === 'web') return webUnavailable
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
        detail: {
            notifications: host === 'web'
                ? 'Check your connection and try again.'
                : 'Check that this device allows notifications, then try again.',
            enableNotifications: host === 'web'
                ? 'Check your connection and make sure this site can show notifications.'
                : 'Check your connection and device permissions, then try again.',
            disableNotifications: 'Alerts may still arrive. Check your connection and try again.',
        }[action],
        action: 'notifications',
        error: true,
    }
}
