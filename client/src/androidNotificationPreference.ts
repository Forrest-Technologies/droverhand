import type { Request } from './client.ts'
import {
    notificationFailure,
    notificationPreference,
    type NotificationAction,
    type NotificationPreference,
} from './notificationPreference.ts'
import type { NotificationState } from './pushHandlers.ts'

export type Distributor = { id: string; name: string }
type Options = { distributors: Distributor[]; selected?: string; problem?: string }

export type DeliveryPreference = NotificationPreference & {
    delivery?: string
    alternative?: 'unified' | 'default'
    distributors?: Distributor[]
}

export async function androidNotificationPreference(
    request: Request,
    state: NotificationState,
    action: NotificationAction,
    choose: boolean,
): Promise<DeliveryPreference> {
    if (action === 'enableNotifications' && state.status === 'unconfigured') {
        return notificationFailure(action, undefined, 'android')
    }
    // Removal reports the old provider’s state. Only a fresh read describes default delivery.
    if (action === 'disableNotifications' && state.status === 'off' && !state.problem) {
        try {
            state = await request<NotificationState>('notifications')
        } catch (error) {
            return notificationFailure('notifications', error, 'android')
        }
    }
    const view = notificationPreference(state, action, 'android')
    const on = state.status === 'on'
    if (state.status === 'signed-out') return view
    // An uninstalled distributor reports a problem while the registration is still on.
    if (view.error && !(on && action === 'notifications')) return view
    if (!on && view.action === 'notifications') return view
    if (!on && !choose) {
        if (view.action === 'enableNotifications') {
            return {
                ...view,
                note: (state.permission === 'undetermined' ? 'Android may ask for permission. ' : '') +
                    'Expo receives a device identifier.',
                alternative: 'unified',
            }
        }
        return {
            title: 'Default delivery unavailable',
            detail: 'This device can’t use Expo for alerts. You can check for a UnifiedPush app instead.',
            alternative: 'unified',
        }
    }

    // Inspect installed apps only for an explicit choice or to identify the saved delivery method.
    let options: Options
    try {
        options = await request<Options>('unifiedPushOptions')
    } catch (error) {
        const failure = notificationFailure('notifications', error, 'android')
        if (!failure.error) return failure
        options = { distributors: [], problem: failure.title }
    }
    const { selected, distributors, problem } = options
    if (on) {
        const current = distributors.find(app => app.id === selected)
        if (selected && !current) {
            return {
                title: 'UnifiedPush app missing',
                detail: 'Reinstall the app and check again, or turn off notifications to choose another service.',
                action: 'disableNotifications',
                recheck: true,
                error: true,
            }
        }
        if (view.error) return { ...view, action: 'disableNotifications', recheck: true }
        if (problem) {
            return {
                ...view,
                note: 'Couldn’t check the delivery service. Check again or turn off notifications.',
                recheck: true,
            }
        }
        return {
            ...view,
            delivery: current ? 'UnifiedPush via ' + current.name : 'Delivery through Expo',
            privacy: 'Turn off notifications before switching ' + (current ? 'apps or services.' : 'to UnifiedPush.'),
        }
    }
    if (selected) return notificationFailure('notifications', undefined, 'android')
    if (problem || !distributors.length) {
        return {
            title: problem ? 'UnifiedPush unavailable' : 'No UnifiedPush apps installed',
            detail: problem
                ? 'Check that this version of DroverHand supports UnifiedPush, then check again.'
                : 'Install a UnifiedPush distributor you trust on this device, then check again.',
            action: 'notifications',
            error: !!problem,
            alternative: 'default',
        }
    }
    return {
        title: 'Choose a UnifiedPush app',
        detail: 'Use a distributor you trust. It will handle alerts for all your spaces on this server.',
        note: 'Your server gets a delivery address. The distributor relays encrypted alerts without message text.',
        privacy: state.permission === 'granted' ? undefined : 'Android may ask for permission when you turn on alerts.',
        distributors: [...distributors].sort((a, b) => a.name.localeCompare(b.name)),
        alternative: 'default',
    }
}
