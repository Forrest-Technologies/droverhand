import type { Desktop } from './desktop'

export type WhileWorking = 'queue' | 'steer'
export const actionName = { queue: 'Queue', steer: 'Steer' } as const
export function alternative(action: WhileWorking): WhileWorking {
    return action === 'queue' ? 'steer' : 'queue'
}
/** Plain sends with Enter alone, and starts a new line with Ctrl or Cmd + Enter. */
export type SendShortcut = 'Enter' | 'Plain' | 'Modified' | 'Button'
type Key = {
    keyCode?: number
    key: string
    metaKey?: boolean
    ctrlKey?: boolean
    isComposing?: boolean
    shiftKey?: boolean
    altKey?: boolean
}
/** Whether Enter was pressed alone or with Ctrl or Cmd, outside an input method. */
function enter(key: Key): 'alone' | 'modified' | undefined {
    if (key.key !== 'Enter' || key.isComposing || key.keyCode === 229 || key.shiftKey || key.altKey) return
    if (!key.metaKey && !key.ctrlKey) return 'alone'
    return key.metaKey && key.ctrlKey ? undefined : 'modified'
}
export function sendGesture(key: Key, shortcut: SendShortcut = 'Modified') {
    const pressed = enter(key)
    return pressed === 'alone' ? shortcut === 'Enter' || shortcut === 'Plain'
        : pressed === 'modified' && (shortcut === 'Enter' || shortcut === 'Modified')
}
export function lineGesture(key: Key, shortcut: SendShortcut) {
    return shortcut === 'Plain' && enter(key) === 'modified'
}

export type ChatPreferences = {
    shortcut: SendShortcut
    statusBar: boolean
    contextRing: boolean
    busy: WhileWorking
    scrolling: 'PauseAtStart' | 'FollowLatest'
    moreOpen: boolean
    sidebar: 'Narrow' | 'Regular' | 'Roomy'
    width: 'Standard' | 'Wide' | 'Full'
    layout: 'Theme' | 'Bubbles' | 'Document'
    time: 'TwelveHour' | 'TwentyFourHour' | 'Relative'
    /** Simple names each tool call. Verbose lets a person open a call to read its arguments and result. */
    toolCalls: 'Simple' | 'Verbose'
}
export const defaults: ChatPreferences = {
    shortcut: 'Enter',
    statusBar: true,
    contextRing: true,
    busy: 'queue',
    scrolling: 'PauseAtStart',
    width: 'Standard',
    moreOpen: false,
    sidebar: 'Regular',
    layout: 'Theme',
    time: 'TwelveHour',
    toolCalls: 'Simple',
}
export const standardColumn = 724
export function readingStyle(value: ChatPreferences, document?: boolean, desktop?: Desktop) {
    return {
        document: value.layout === 'Document' || (value.layout === 'Theme' && !!document),
        maxWidth: value.width === 'Full' ? undefined : value.width === 'Wide' ? desktop?.wideColumn ?? 864 : desktop?.column ?? standardColumn,
    }
}
