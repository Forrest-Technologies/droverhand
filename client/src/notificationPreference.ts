import {
    expoExchangeFailed,
    expoExchangeUnreachable,
    expoNativeDenied,
    expoNativeRegisterFailed,
} from './expoNative.ts'
import type { NotificationState } from './pushHandlers.ts'
import { pushRegistrationRefused, pushUnreachable } from './push/lifecycle.ts'

export const notificationActions = {
    notifications: 'Check again',
    enableNotifications: 'Turn on notifications',
    disableNotifications: 'Turn off notifications',
}
export type NotificationAction = keyof typeof notificationActions
type Host = 'device' | 'windows' | 'linux' | 'web' | 'ios' | 'mac' | 'android'

export function notificationHost(os: string, catalyst: boolean): Host {
    if (os === 'ios') return catalyst ? 'mac' : 'ios'
    if (os === 'web' || os === 'android' || os === 'windows' || os === 'linux') return os
    return 'device'
}

const permissionHelp = {
    web: 'Allow notifications in your browser’s site settings, then check again.',
    ios: 'In Settings, turn on Allow Notifications for DroverHand. Return here to finish turning on alerts for this account.',
    mac: 'In System Settings, open Notifications and allow alerts for DroverHand. Return here to finish turning on alerts for this account.',
    android: 'In Settings, open Apps, choose DroverHand and turn on notifications. Then check again.',
    windows: 'In Windows Settings, open Notifications and allow DroverHand. Then check again.',
    linux: 'In your system settings, open Notifications and allow DroverHand. Then check again.',
    device: 'Allow notifications for DroverHand in your device settings, then check again.',
}

export type NotificationPreference = {
    title: string
    detail: string
    note?: string
    privacy?: string
    crewHint?: string
    action?: NotificationAction
    recheck?: boolean
    openSettings?: boolean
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
    const apple = host === 'ios' || host === 'mac'
    if (state.status === 'signed-out') {
        return { title: 'Signed out', detail: 'Sign in again to manage notifications for your account.' }
    }
    if (state.status === 'unconfigured') {
        if (web) return webUnavailable
        return {
            title: 'Unavailable in this app',
            detail: host === 'device'
                ? 'Use a version of the mobile app that supports push notifications.'
                : 'This version of DroverHand isn’t set up for notifications. Check Chats for updates.',
        }
    }

    const failed = () => notificationFailure(action, undefined, host)
    if (state.status !== 'on' && state.status !== 'off') return failed()
    const on = state.status === 'on'
    if (host === 'windows') {
        const wanted = action === 'notifications' ? on : action === 'enableNotifications'
        return on === wanted ? windowsPreference(on) : failed()
    }
    if (host === 'linux') return {
        title: 'On while DroverHand is open',
        detail: 'Your desktop tells you when a bot finishes or needs your approval and another window is in front. To turn this off, open Notifications in your system settings.',
        privacy: 'A notification names the bot. It never shows what the bot wrote.',
    }
    if (action === 'disableNotifications') {
        if (on || state.problem) return failed()
        if (state.permission === 'denied') {
            return {
                title: web ? 'Off in this browser' : 'Off for this account',
                detail: web
                    ? 'To turn alerts back on, allow notifications in your browser’s site settings, then check again.'
                    : permissionHelp[host],
                action: 'notifications',
                openSettings: apple,
            }
        }
    }
    const unavailable = state.available === false || state.permission === 'unavailable'
    const blocked = state.permission === 'denied' || (web && on && state.permission === 'undetermined')
    if (blocked && (web || !unavailable)) {
        return {
            title: (on ? 'On, but blocked by this ' : 'Blocked by this ') + (web ? 'browser' : 'device'),
            detail: permissionHelp[host],
            action: on ? 'disableNotifications' : 'notifications',
            recheck: on,
            openSettings: apple,
        }
    }
    if (unavailable) {
        return {
            title: web ? 'Not supported in this browser' : 'Unavailable on this device',
            detail: on
                ? 'You can still turn off notifications for this account.'
                : web
                  ? 'Open this site over HTTPS in a browser that supports web notifications.'
                  : 'Check Chats for updates on this device.',
            action: on ? 'disableNotifications' : undefined,
        }
    }
    const canAsk = !on && state.permission === 'undetermined'
    if (state.available !== true || (state.permission !== 'granted' && !canAsk)) {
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
    if (state.problem || (!web && action === 'enableNotifications' && !on)) {
        return notificationFailure(action, state.problem ? new Error(state.problem) : undefined, host)
    }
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
    const privacy = host === 'mac'
        ? 'Alerts leave out message text.'
        : 'Alerts leave out message text. Where supported, ongoing status shows only whether work is running or waiting.'
    if (on) {
        return {
            title: 'On for this account',
            detail: 'Applies to all your spaces on this server. System settings can still silence alerts.',
            note: (host === 'mac' ? 'Click' : 'Tap') +
                ' an alert to review updates. Opening it never approves a request.',
            privacy,
            crewHint: 'To mute one bot, choose Notifications on its card in Crew.',
            action: 'disableNotifications',
        }
    }
    return {
        title: 'Off for this account',
        detail: 'Get alerts when a bot finishes, fails or needs your input in any space on this server.',
        note: (canAsk ? 'You may be asked for permission. ' : '') + 'The push service receives a device identifier.',
        privacy,
        action: 'enableNotifications',
    }
}

/** The Windows app sends its own notifications, so it has to keep running. */
function windowsPreference(on: boolean): NotificationPreference {
    const running = 'after you close its window, and starts when you sign in to Windows.'
    const privacy = 'A notification names the bot. It never shows what the bot wrote.'
    if (!on) return {
        title: 'Off on this computer',
        detail: 'Get alerts when a bot finishes, fails or needs your approval in the space you have open.',
        note: 'DroverHand then keeps running beside the clock ' + running,
        privacy,
        action: 'enableNotifications',
    }
    return {
        title: 'On for this computer',
        detail: 'DroverHand keeps running beside the clock ' + running,
        note: 'Click an alert to open its chat. Alerts cover the space you have open. Windows Settings can still silence them.',
        privacy,
        crewHint: 'To mute one bot, choose Notifications on its card in Crew.',
        action: 'disableNotifications',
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
            detail: 'Ask the server operator to enable notifications before you try again.',
            action: 'notifications',
        }
    }
    if (message === expoNativeDenied) {
        return {
            title: 'Blocked by this ' + (host === 'web' ? 'browser' : 'device'),
            openSettings: host === 'ios' || host === 'mac',
            detail: host === 'web'
                ? 'Allow notifications in your browser’s site settings, then check again.'
                : permissionHelp[host],
            action: 'notifications',
            error: true,
        }
    }
    if (host === 'windows' && action !== 'notifications') {
        return {
            title: 'Couldn’t turn notifications ' + (action === 'enableNotifications' ? 'on' : 'off'),
            detail: 'Windows couldn’t save this setting. Try again.',
            action: 'notifications',
            error: true,
        }
    }
    if (action === 'enableNotifications' && host !== 'web') {
        const recovery = registrationRecovery(message, host)
        if (recovery) return {
            title: 'Couldn’t turn notifications on',
            detail: recovery,
            action: 'enableNotifications',
            error: true,
        }
    }
    if (message === pushUnreachable || message === 'Couldn’t connect. Try again.') {
        return {
            title: 'Couldn’t turn notifications on',
            detail: 'Check your connection, then try again.',
            action: 'enableNotifications',
            error: true,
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

function registrationRecovery(message: string, host: Host): string | undefined {
    switch (message) {
        case expoNativeRegisterFailed:
            return host === 'android'
                ? 'This device couldn’t get a notification token from Firebase. Try again.'
                : 'This device couldn’t get a notification token from Apple. Try again.'
        case expoExchangeUnreachable:
            return 'Couldn’t reach Expo. Check your connection and try again.'
        case expoExchangeFailed:
        case 'This device did not give a usable notification token.':
            return 'Expo didn’t return a usable notification token. Try again.'
        case 'This device did not give a usable installation id.':
        case 'The device could not save the notification setting.':
        case 'The device could not read the saved notification setting.':
        case 'Secure storage is unavailable for this session.':
            return 'Couldn’t save the registration on this device. Unlock it and try again.'
        case pushRegistrationRefused:
            return 'DroverHand couldn’t register this device on your server. Try again.'
    }
}

export type NotificationOffer = 'welcome' | 'reminder'

export function notificationOffer(saved: unknown, startedRun: boolean): NotificationOffer | undefined {
    if (saved === 'dismissed') return
    if (saved === 'later') return startedRun ? 'reminder' : undefined
    return 'welcome'
}

export function notificationInvitation(state: NotificationState, host: Host): NotificationPreference | undefined {
    if (state.status !== 'off' || !state.available || state.problem) return
    if (host === 'windows' || host === 'device') return
    if (state.permission === 'denied') return notificationPreference(state, 'notifications', host)
    // Android versions without a runtime prompt can allow alerts before account opt-in.
    if (state.permission !== 'undetermined' && !(host === 'android' && state.permission === 'granted')) return
    return {
        title: 'Stay updated on your bots',
        detail: 'Get notified when a bot finishes, fails or needs your approval in any space on this server.',
        note: 'Alerts leave out message text.',
        action: 'enableNotifications',
    }
}
