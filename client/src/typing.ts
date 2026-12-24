import type { Desktop } from './desktop'

export type WhileWorking = 'queue' | 'steer'
export const actionName = { queue: 'Queue', steer: 'Steer' } as const
export function alternative(action: WhileWorking): WhileWorking {
    return action === 'queue' ? 'steer' : 'queue'
}
export type SendShortcut = 'Enter' | 'Modified' | 'Button'
type Key = {
    keyCode?: number
    key: string
    metaKey?: boolean
    ctrlKey?: boolean
    isComposing?: boolean
    shiftKey?: boolean
    altKey?: boolean
}
export function sendGesture(key: Key, shortcut: SendShortcut = 'Modified') {
    return (
        key.key === 'Enter' &&
        shortcut !== 'Button' &&
        !key.isComposing &&
        key.keyCode !== 229 &&
        !key.shiftKey &&
        !key.altKey &&
        (!!key.metaKey !== !!key.ctrlKey || (shortcut === 'Enter' && !key.metaKey && !key.ctrlKey))
    )
}

export type ChatPreferences = {
    shortcut: SendShortcut
    statusBar: boolean
    contextRing: boolean
    busy: WhileWorking
    scrolling: 'PauseAtStart' | 'FollowLatest'
    sidebar: 'Narrow' | 'Regular' | 'Roomy'
    width: 'Standard' | 'Wide' | 'Full'
    layout: 'Theme' | 'Bubbles' | 'Document'
    time: 'TwelveHour' | 'TwentyFourHour' | 'Relative'
}
export const defaults: ChatPreferences = {
    shortcut: 'Enter',
    statusBar: true,
    contextRing: true,
    busy: 'queue',
    scrolling: 'PauseAtStart',
    width: 'Standard',
    sidebar: 'Regular',
    layout: 'Theme',
    time: 'TwelveHour',
}
export function readingStyle(value: ChatPreferences, document?: boolean, desktop?: Desktop) {
    return {
        document: value.layout === 'Document' || (value.layout === 'Theme' && !!document),
        maxWidth: value.width === 'Full' ? undefined : value.width === 'Wide' ? desktop?.wideColumn ?? 864 : desktop?.column ?? 724,
    }
}
