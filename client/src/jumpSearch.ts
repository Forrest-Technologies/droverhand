import type { Bot, Thread } from './client.ts'
import { connections, tabs, type ConnectionTab, type Setting, type Tab } from './screenRoutes.ts'

export type Place =
    | { kind: 'setup' }
    | { kind: 'bot'; bot: Bot }
    | { kind: 'chat'; thread: Thread }
    | { kind: 'screen'; tab: Tab }
    | { kind: 'setting'; panel: Setting }
    | { kind: 'connection'; section: ConnectionTab }

export type Destination = {
    key: string
    title: string
    detail?: string
    place: Place
}

const settings: Record<Setting, [string, string?]> = {
    about: ['About', 'version install updates notices'],
    aboutYou: ['About you', 'notes'],
    appearance: ['Appearance', 'theme mode light dark black accent text motion'],
    approvals: ['Approvals', 'tool requests'],
    defaults: ['Bot defaults', 'new bots'],
    chatsModel: ['Model for your chats', 'new chat default'],
    device: ['Chat on this device', 'layout reading sending keyboard'],
    password: ['Change password'],
    'Fallback models': ['Fallback models'],
    memoryModels: ['Memory models'],
    replyStyle: ['My reply style'],
    notifications: ['Notifications', 'alerts'],
    routines: ['Routines', 'schedules'],
    rules: ['Rules for all bots'],
    instructions: ['Shared instructions'],
    Status: ['Status', 'health server policy'],
    storage: ['Storage', 'files s3 azure blob webdav'],
    usage: ['Usage'],
    voiceOptions: ['Voice', 'dictation read aloud calls avatars'],
}

export function destinations(bots: Bot[] | undefined, threads: Thread[], manage: boolean): Destination[] {
    const rows: Destination[] = []
    if (manage && bots?.length === 0)
        rows.push({ key: 'setup', title: 'Set up your first bot', place: { kind: 'setup' } })
    const crew = new Map((bots ?? []).filter(bot => bot.status !== 'removed').map(bot => [bot.id, bot]))
    for (const bot of crew.values()) {
        rows.push({ key: 'bot:' + bot.id, title: bot.name, detail: bot.handle, place: { kind: 'bot', bot } })
    }
    for (const thread of threads) {
        const bot = crew.get(thread.botId)
        if ((!thread.isYours && !bot) || thread.isMain) continue
        rows.push({ key: 'chat:' + thread.id, title: thread.title || (thread.isYours ? 'New chat' : 'Side chat'), detail: bot?.name,
            place: { kind: 'chat', thread } })
    }
    for (const panel of Object.keys(settings) as Setting[]) {
        if (!manage && (panel === 'rules' || panel === 'Status' || panel === 'storage')) continue
        // Only the server owner has this one, and nothing here says who that is. Settings asks the server.
        if (panel === 'memoryModels') continue
        rows.push({ key: 'setting:' + panel, title: settings[panel][0], place: { kind: 'setting', panel } })
    }
    for (const tab of tabs) rows.push({ key: tab, title: tab, place: { kind: 'screen', tab } })
    for (const section of Object.keys(connections) as ConnectionTab[]) {
        rows.push({ key: 'connection:' + section, title: section, detail: 'Connections', place: { kind: 'connection', section } })
    }
    return rows
}

function rank({ title, place }: Destination, query: string, words: string[]) {
    const name = title.toLowerCase()
    const extra = place.kind === 'bot' ? place.bot.handle : place.kind === 'setting' ? settings[place.panel][1] : ''
    const alias = extra?.toLowerCase() ?? ''
    if (name.startsWith(query) || (place.kind === 'bot' && alias.startsWith(query))) return 0
    const text = name + ' ' + alias
    if (!words.every(word => text.includes(word))) return -1
    const parts = text.split(/[\s._-]+/)
    return words.every(word => parts.some(part => part.startsWith(word))) ? 1 : 2
}

export const groupSize = 5

export function jumpGroups(rows: Destination[], input: string, recent: string[]) {
    const query = input.trim().toLowerCase()
    const words = query.split(/\s+/)
    if (!query) {
        const places = new Map(rows.map(row => [row.key, row]))
        const last = recent.flatMap(key => places.get(key) ?? []).slice(0, groupSize)
        return [
            { name: 'Recent', items: last },
            { name: 'Screens', items: rows.filter(row => (row.place.kind === 'screen' || row.place.kind === 'setup') && !last.includes(row)) },
        ].filter(group => group.items.length)
    }
    const matches = rows.map(row => ({ row, score: rank(row, query, words) })).filter(entry => entry.score >= 0)
    const group = (name: string, ...kinds: Place['kind'][]) => {
        const found = matches.filter(({ row }) => kinds.includes(row.place.kind))
        found.sort((a, b) => {
            if (a.score !== b.score) return a.score - b.score
            const left = a.row.place, right = b.row.place
            if (left.kind === 'chat' && right.kind === 'chat')
                return Date.parse(right.thread.lastActivityAt) - Date.parse(left.thread.lastActivityAt)
            return a.row.title.localeCompare(b.row.title)
        })
        return { name, items: found.map(match => match.row) }
    }
    return [group('Bots', 'bot'), group('Chats', 'chat'), group('Settings', 'setting'), group('Screens', 'screen', 'connection', 'setup')]
        .filter(group => group.items.length)
}
