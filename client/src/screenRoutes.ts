import { isUuid } from './attachmentBounds.ts'
import type { Bot, Request, Thread } from './client.ts'

const more = ['Projects', 'Files', 'Pages', 'Knowledge', 'Crew', 'Skills', 'Connections', 'Computers'] as const
export const tabs = ['Chats', ...more, 'Settings'] as const
export const dock = ['Chats', 'Jump', 'More', 'Settings'] as const
export type Tab = typeof tabs[number]

/** A direct address can open More without changing the saved preference. */
export function workspaceNavigation(tab: Tab, wide: boolean, saved: boolean) {
    const places = more.filter(t => wide || (t !== 'Knowledge' && t !== 'Skills'))
    const current = places.find(t => t === tab)
    // On phones Settings leads to Knowledge. Skills is reached from Crew or a conversation.
    const at = !wide && tab === 'Knowledge' ? 'Settings' : tab
    return { places, current, at, expanded: !!current || saved }
}

export const connections = {
    Models: '/connections', Tools: '/connections/tools', 'Decision model': '/connections/decision-model',
    Git: '/connections/git', Phone: '/connections/phone',
    Extensions: '/connections/extensions',
} as const
export type ConnectionTab = keyof typeof connections
const settings = {
    about: 'about', password: 'change-password', appearance: 'appearance', device: 'chat', notifications: 'notifications',
    Status: 'status', 'Fallback models': 'fallback-models', usage: 'usage', voiceOptions: 'voice',
    instructions: 'instructions', rules: 'rules', approvals: 'approvals', routines: 'routines',
    defaults: 'bot-defaults', chatsModel: 'your-chats-model', replyStyle: 'reply-style', aboutYou: 'about-you', memoryModels: 'memory-models', storage: 'storage',
} as const
export type Setting = keyof typeof settings
export type RecordsTab = 'Chats' | 'Files' | 'Memory'
export type CrewView = 'edit' | 'console' | 'tools' | 'skills' | 'initiative' | 'create'
export type Screen =
    | { tab: 'Chats'; thread?: string; bot?: string; project?: string; records?: RecordsTab; create?: boolean }
    | { tab: 'Projects'; project?: string; file?: string }
    | { tab: 'Files' }
    | { tab: 'Pages'; page?: string }
    | { tab: 'Knowledge'; base?: string; page?: string }
    | { tab: 'Crew'; bot?: string; view?: CrewView }
    | { tab: 'Skills' }
    | { tab: 'Connections'; section?: ConnectionTab }
    | { tab: 'Settings'; panel?: Setting }
    | { tab: 'Computers' }

function valid(id: string) {
    return isUuid(id) && id !== '00000000-0000-0000-0000-000000000000'
}

export function chatPath(id: string) {
    return valid(id) ? '/chats/' + id : '/chats'
}

export function recordsPath(bot: string, tab: RecordsTab) {
    if (!valid(bot)) return '/chats'
    return '/talk/' + bot + '/' + (tab === 'Chats' ? 'side' : tab.toLowerCase())
}

export function crewPath(bot: string, view: CrewView) {
    if (!valid(bot)) return '/crew'
    const suffix = view === 'edit' ? '' : '/' + (view === 'console' ? 'sandbox' : view)
    return '/crew/' + bot + suffix
}

export function projectPath(id: string, file?: string) {
    if (!valid(id)) return '/projects'
    return '/projects/' + id + (file && valid(file) ? '/files/' + file : '')
}

export function pagesPath(page?: string) {
    return page && valid(page) ? '/pages/' + page : '/pages'
}

export function knowledgePath({ base, page }: { base?: string; page?: string }) {
    if (!base || !valid(base)) return '/knowledge'
    return '/knowledge/' + base + (page && valid(page) ? '/' + page : '')
}

export function settingsPath(panel?: Setting) {
    return panel ? '/settings/' + settings[panel] : '/settings'
}

// Consume only the pathname. Never use a return URL, a query, a fragment or free text as a destination.
export function readScreen(path: string): Screen | undefined {
    if (path.length > 2048 || !path.startsWith('/') || path.includes('//')) return
    const clean = path.replace(/\/$/, '')
    if (['', '/index.html', '/sign-in', '/setup', '/setup/model', '/setup/bot', '/chats'].includes(clean))
        return { tab: 'Chats' }
    if (clean === '/projects') return { tab: 'Projects' }
    if (clean === '/files') return { tab: 'Files' }
    if (clean === '/pages') return { tab: 'Pages' }
    if (clean === '/knowledge') return { tab: 'Knowledge' }
    if (clean === '/chats/new') return { tab: 'Chats', create: true }
    if (clean === '/crew' || clean === '/bots') return { tab: 'Crew' }
    if (clean === '/crew/new' || clean === '/bots/new') return { tab: 'Crew', view: 'create' }
    if (clean === '/skills' || clean === '/connections/skills') return { tab: 'Skills' }
    if (clean === '/computers') return { tab: 'Computers' }
    if (clean === '/settings') return { tab: 'Settings' }
    for (const panel of Object.keys(settings) as Setting[]) {
        if (clean === settingsPath(panel) || clean === '/' + settings[panel]) return { tab: 'Settings', panel }
    }
    for (const section of Object.keys(connections) as ConnectionTab[]) {
        const old = section === 'Phone' ? '/tools/phone' : '/' + section.toLowerCase()
        if (clean === connections[section] || clean === old || (section === 'Models' && clean === '/connections/models'))
            return { tab: 'Connections', section }
    }
    const [, root, id, part, child, last, extra] = clean.split('/')
    if (!id || !valid(id) || extra) return
    if (root === 'pages') {
        return valid(id) && !part ? { tab: 'Pages', page: id } : undefined
    }
    if (root === 'knowledge') {
        if (!part) return { tab: 'Knowledge', base: id }
        return valid(part) && !child ? { tab: 'Knowledge', base: id, page: part } : undefined
    }
    if (root === 'projects') {
        if (!part) return { tab: 'Projects', project: id }
        if (part === 'files' && valid(child) && !last) return { tab: 'Projects', project: id, file: child }
        if (part === 'chat' && valid(child) && valid(last))
            return { tab: 'Chats', thread: last, project: id, bot: child }
    }
    if ((root === 'threads' || root === 'chats') && !part) return { tab: 'Chats', thread: id }
    if ((root === 'bots' || root === 'crew') && !child) {
        if (!part) return { tab: 'Crew', bot: id, view: 'edit' }
        if (part === 'sandbox') return { tab: 'Crew', bot: id, view: 'console' }
        if (part === 'initiative' || part === 'tools' || part === 'skills') return { tab: 'Crew', bot: id, view: part }
    }
    if (root !== 'talk') return
    if (part === 'work' && valid(child) && valid(last)) return { tab: 'Chats', thread: last, bot: child }
    if (last) return
    if (part === 'side' && valid(child)) return { tab: 'Chats', thread: child, bot: id }
    if (part === 'side' && (!child || child === 'new'))
        return { tab: 'Chats', bot: id, records: 'Chats', create: !!child }
    if (part === 'activity' && (!child || valid(child))) return { tab: 'Chats', bot: id }
    if (child) return
    if (part === 'screen') return { tab: 'Crew', bot: id, view: 'console' }
    if (part === 'files' || part === 'memory')
        return { tab: 'Chats', bot: id, records: part === 'files' ? 'Files' : 'Memory' }
    if (!part || part === 'summary') return { tab: 'Chats', bot: id }
}

// Only the signed-in space can resolve a bookmark. Opening a bot's old address must never PUT a main thread.
export async function linkedChat(screen: Extract<Screen, { tab: 'Chats' }>, request: Request) {
    const [crew, list, target] = await Promise.all([
        request<Bot[]>('bots'), request<Thread[]>('inbox'),
        screen.thread ? request<Thread>('thread', { thread: screen.thread }).catch(() => undefined) : undefined,
    ])
    const bot = crew.find(b => b.id === screen.bot)
    const thread = screen.thread ? target : list.find(t => t.isMain && t.botId === screen.bot)
    const unavailable = { crew, list, unavailable: true } as const
    if (screen.bot && !bot) return unavailable
    if (screen.thread && (target?.id !== screen.thread || (screen.bot && target.botId !== screen.bot) ||
        (screen.project && target.projectId !== screen.project))) return unavailable
    if (screen.bot && !screen.records && !thread) return unavailable
    return { crew, list, bot, thread, unavailable: false } as const
}
