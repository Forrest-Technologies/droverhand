// Device chat preferences. There is no v1 HTTP contract for them: the managed
// client keeps them on the device, and busy-send is per signed-in person.

import type { SecretStore } from './session.ts'
import { defaults, type ChatPreferences, type WhileWorking } from './typing.ts'

export const typingActions = ['typing'] as const

const displayKey = 'drover.chat.typing.v1'
const busyPrefix = 'drover.chat.busy.v1:'
export function isChatPreferenceKey(key: string) {
    return key === displayKey || (key.startsWith(busyPrefix) && key.length > busyPrefix.length)
}

function isShortcut(value: unknown): value is ChatPreferences['shortcut'] {
    return value === 'Enter' || value === 'Plain' || value === 'Modified' || value === 'Button'
}

const layouts = new Set(['Theme', 'Bubbles', 'Document'])
const sidebars = new Set(['Narrow', 'Regular', 'Roomy'])
const widths = new Set(['Standard', 'Wide', 'Full'])
const times = new Set(['TwelveHour', 'TwentyFourHour', 'Relative'])
const scrolls = new Set(['PauseAtStart', 'FollowLatest'])
const busyModes = new Set(['queue', 'steer'])
const toolCallDetails = new Set(['Simple', 'Verbose'])

export function createChatTyping(store?: SecretStore) {
    const memory = new Map<string, string>()

    async function read(userId: string | null): Promise<ChatPreferences> {
        const display = parseDisplay(await stored(displayKey))
        const busy = userId ? busyOf(await stored(busyKey(userId))) : defaults.busy
        return { ...defaults, ...display, busy }
    }

    async function write(userId: string | null, args: Record<string, unknown>): Promise<ChatPreferences> {
        const current = await read(userId)
        const next = apply(current, args)
        await persist(displayKey, JSON.stringify({
            shortcut: next.shortcut,
            statusBar: next.statusBar,
            contextRing: next.contextRing,
            layout: next.layout,
            width: next.width,
            sidebar: next.sidebar,
            moreOpen: next.moreOpen,
            time: next.time,
            scrolling: next.scrolling,
            toolCalls: next.toolCalls,
        }))
        if (userId && next.busy !== current.busy) await persist(busyKey(userId), next.busy)
        return next
    }

    async function stored(key: string): Promise<string | null> {
        const cached = memory.get(key)
        if (cached !== undefined) return cached
        if (!store) return null
        try {
            const value = await store.get(key)
            if (value !== null) memory.set(key, value)
            return value
        } catch {
            throw new Error('The device could not read the chat preferences.')
        }
    }

    async function persist(key: string, value: string): Promise<void> {
        memory.set(key, value)
        if (!store) return
        try {
            await store.set(key, value)
        } catch {
            memory.delete(key)
            throw new Error('The device could not save the chat preferences.')
        }
    }

    return { read, write }
}

export async function handleTyping(
    typing: ReturnType<typeof createChatTyping>,
    userId: string | null,
    args: Record<string, unknown> = {},
): Promise<ChatPreferences> {
    const updates = preferenceUpdates(args)
    if (Object.keys(updates).length === 0) return typing.read(userId)
    return typing.write(userId, updates)
}

function preferenceUpdates(args: Record<string, unknown>): Record<string, unknown> {
    const updates: Record<string, unknown> = {}
    for (const key of ['shortcut', 'statusBar', 'contextRing', 'busy', 'scrolling', 'width', 'sidebar', 'moreOpen', 'layout', 'time', 'toolCalls'] as const) {
        if (key in args) updates[key] = args[key]
    }
    return updates
}

function apply(current: ChatPreferences, args: Record<string, unknown>): ChatPreferences {
    const next = { ...current }
    if ('shortcut' in args) {
        if (!isShortcut(args.shortcut)) throw new Error('Choose a send shortcut.')
        next.shortcut = args.shortcut
    }
    if ('moreOpen' in args) {
        if (typeof args.moreOpen !== 'boolean') throw new Error('Choose whether to keep More open.')
        next.moreOpen = args.moreOpen
    }
    if ('statusBar' in args) {
        if (typeof args.statusBar !== 'boolean') throw new Error('Choose whether to show the conversation status bar.')
        next.statusBar = args.statusBar
    }
    if ('contextRing' in args) {
        if (typeof args.contextRing !== 'boolean') throw new Error('Choose whether to show how full the context is.')
        next.contextRing = args.contextRing
    }
    if ('busy' in args) next.busy = choice(args.busy, busyModes, 'Choose how sending works while the bot is busy.') as WhileWorking
    if ('scrolling' in args) next.scrolling = choice(args.scrolling, scrolls, 'Choose how long replies scroll.') as ChatPreferences['scrolling']
    if ('sidebar' in args) next.sidebar = choice(args.sidebar, sidebars, 'Choose a sidebar width.') as ChatPreferences['sidebar']
    if ('width' in args) next.width = choice(args.width, widths, 'Choose a chat width.') as ChatPreferences['width']
    if ('layout' in args) next.layout = choice(args.layout, layouts, 'Choose a message layout.') as ChatPreferences['layout']
    if ('time' in args) next.time = choice(args.time, times, 'Choose how times are shown.') as ChatPreferences['time']
    if ('toolCalls' in args) {
        next.toolCalls = choice(args.toolCalls, toolCallDetails, 'Choose how much of each tool call to show.') as ChatPreferences['toolCalls']
    }
    return next
}

function parseDisplay(value: string | null): Partial<ChatPreferences> {
    if (!value) return {}
    try {
        const record = JSON.parse(value) as Record<string, unknown>
        const parsed: Partial<ChatPreferences> = {}
        if (isShortcut(record.shortcut)) parsed.shortcut = record.shortcut
        if (typeof record.statusBar === 'boolean') parsed.statusBar = record.statusBar
        if (typeof record.contextRing === 'boolean') parsed.contextRing = record.contextRing
        if (typeof record.layout === 'string' && layouts.has(record.layout)) parsed.layout = record.layout as ChatPreferences['layout']
        if (typeof record.moreOpen === 'boolean') parsed.moreOpen = record.moreOpen
        if (typeof record.sidebar === 'string' && sidebars.has(record.sidebar))
            parsed.sidebar = record.sidebar as ChatPreferences['sidebar']
        if (typeof record.width === 'string' && widths.has(record.width)) parsed.width = record.width as ChatPreferences['width']
        if (typeof record.time === 'string' && times.has(record.time)) parsed.time = record.time as ChatPreferences['time']
        if (typeof record.toolCalls === 'string' && toolCallDetails.has(record.toolCalls)) {
            parsed.toolCalls = record.toolCalls as ChatPreferences['toolCalls']
        }
        if (typeof record.scrolling === 'string' && scrolls.has(record.scrolling)) {
            parsed.scrolling = record.scrolling as ChatPreferences['scrolling']
        }
        return parsed
    } catch {
        return {}
    }
}

function busyOf(value: string | null): WhileWorking {
    return value === 'steer' || value === 'queue' ? value : defaults.busy
}

function busyKey(userId: string): string {
    return `${busyPrefix}${userId}`
}

function choice(value: unknown, allowed: Set<string>, problem: string): string {
    if (typeof value !== 'string' || !allowed.has(value)) throw new Error(problem)
    return value
}
