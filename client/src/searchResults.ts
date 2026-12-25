// The rows of a search in the order they are read, and what is said about them.
import type { Bot, Thread } from './client.ts'
import { inbox, type ChatRow } from './chatIndex.ts'
import {
    chatFileKey, fileKey, hiddenRecents, messageKey, projectKey, recentKey, shownRecents, type FoundPages, type SearchView,
} from './conversationSearch.ts'
import type { RecentSearch } from './recentSearchHandlers.ts'
import type { ConversationFileHit, ProjectFileHit, ProjectHit, SearchHit } from './search.ts'
import { filterArgs, filterChips, type SearchFilters } from './searchFilters.ts'
import { stripMarkdown, type Snippet } from './snippet.ts'

type MoreRow = {
    kind: 'more'; key: 'more:projects' | 'more:files' | 'more:chat-files' | 'more:messages' | 'more:recent'
    title: string; label: string; busy: boolean; problem: string
}
export type ResultRow =
    | { kind: 'heading'; key: string; title: string }
    | { kind: 'bot' | 'conversation'; key: string; chat: ChatRow }
    | { kind: 'project'; key: string; hit: ProjectHit }
    | { kind: 'file'; key: string; hit: ProjectFileHit }
    | { kind: 'chat-file'; key: string; hit: ConversationFileHit }
    | { kind: 'message'; key: string; hit: SearchHit; heading: string; place: string; found: Snippet }
    | MoreRow

export type RecentRow = { kind: 'recent'; key: string; row: RecentSearch } | MoreRow

/** The recent searches, and the button for the ones that do not show. */
export function recentRows(view: SearchView): RecentRow[] {
    const rows: RecentRow[] = shownRecents(view).map(row => ({ kind: 'recent', key: recentKey(row), row }))
    const { loading, problem } = view.recentPage
    if (rows.length && hiddenRecents(view)) rows.push({
        kind: 'more', key: 'more:recent', title: 'Show all recent searches', label: loading ? 'Loading recent searches.' : 'Show all',
        busy: loading, problem: problem && 'DroverHand could not load more recent searches. ' + problem,
    })
    return rows
}

/** Bots and conversations come from the chats that are already here, so they are found at once. */
export function localHits(bots: Bot[], threads: Thread[], { query, filters }: Pick<SearchView, 'query' | 'filters'>) {
    if (!query.trim()) return { bots: [], conversations: [] }
    const words = query.trim().toLowerCase()
    const rows = inbox(bots, threads, query)
    return {
        bots: filterChips(filters).length ? [] : rows.filter(row => !row.thread || row.thread.isMain),
        conversations: rows.filter(({ thread }) => thread && !thread.isMain && inFilters(thread, filters) &&
            !!thread.title?.toLowerCase().includes(words)),
    }
}
// The days and the sender are about messages, and a title has neither.
function inFilters(thread: Thread, filters: SearchFilters) {
    const { bots, project, from, mine } = filters
    const { since, until } = filterArgs(filters, 0)
    return !since && !until && !from && (!mine || !thread.isShared) && (!project || thread.projectId === project.id) &&
        (!bots.length || bots.some(bot => bot.id === thread.botId))
}

export function resultRows(view: SearchView, bots: Bot[], threads: Thread[]): ResultRow[] {
    const local = localHits(bots, threads, view)
    const { messages, projects, files, chatFiles } = view
    const names = new Map(bots.map(bot => [bot.id, bot.name]))
    const sections: { title: string; rows: ResultRow[] }[] = [
        { title: 'Bots', rows: local.bots.map(chat => ({ kind: 'bot', key: 'bot:' + chat.id, chat })) },
        { title: 'Conversations', rows: local.conversations.map(chat => ({ kind: 'conversation', key: 'conversation:' + chat.id, chat })) },
        { title: 'Projects', rows: [
            ...projects.rows.map(hit => ({ kind: 'project' as const, key: projectKey(hit), hit })),
            ...moreOf('projects', 'more:projects', projects),
        ] },
        { title: 'Files', rows: [
            ...chatFiles.rows.map(hit => ({ kind: 'chat-file' as const, key: chatFileKey(hit), hit })),
            ...moreOf('files', 'more:chat-files', chatFiles),
        ] },
        { title: 'Project files', rows: [
            ...files.rows.map(hit => ({ kind: 'file' as const, key: fileKey(hit), hit })),
            ...moreOf('project files', 'more:files', files),
        ] },
        { title: 'Messages', rows: messages.rows.map(hit => messageRow(hit, names)) },
    ]
    const found = sections.filter(section => section.rows.length)
    const rows = found.flatMap(({ title, rows }) =>
        found.length > 1 ? [{ kind: 'heading' as const, key: 'heading:' + title, title }, ...rows] : rows)
    if (messages.older || messages.problem) {
        const title = messages.indexed ? 'Show more results' : 'Search older messages'
        rows.push({ kind: 'more', key: 'more:messages', title, label: messages.loading ? 'Searching.' : title,
            busy: messages.loading, problem: messages.problem && failed(messages.problem) })
    }
    return rows
}

function moreOf(name: string, key: MoreRow['key'], { rows, total, loading, problem }: FoundPages<unknown>): MoreRow[] {
    const left = total - rows.length
    if (left <= 0) return []
    return [{
        kind: 'more', key, title: `Show ${left.toLocaleString()} more ${name}`,
        label: loading ? `Loading more ${name}.` : `Show ${left.toLocaleString()} more`, busy: loading,
        problem: problem && `DroverHand could not load more ${name}. ${problem}`,
    }]
}

function messageRow(hit: SearchHit, names: Map<string, string>): ResultRow {
    const root = hit.rootBotId && names.get(hit.rootBotId)
    return {
        kind: 'message', key: messageKey(hit), hit,
        heading: !names.has(hit.botId) && hit.botName === hit.threadTitle ? (hit.fromBot ? 'Reply' : 'Your message') : (hit.fromBot ? 'Reply from ' : 'Message to ') + hit.botName,
        place: hit.delegated ? root ? 'Delegated work for ' + root : 'Delegated work'
            : hit.inMainConversation ? 'Main conversation' : hit.threadTitle ?? 'Side chat',
        found: stripMarkdown(hit.snippet, hit.matches),
    }
}

const failed = (sentence: string) => 'DroverHand could not search. ' + sentence
const counted = (count: number) => `${count.toLocaleString()} ${count === 1 ? 'result' : 'results'}.`

export type SearchState = {
    kind: 'idle' | 'searching' | 'found' | 'nothing' | 'filtered' | 'failed'
    /** The sentence under the field. A screen reader hears it too. */
    words: string
}
/** Nothing found because of the filters is not the same as nothing found. */
export function searchState(view: SearchView, rows: ResultRow[]): SearchState {
    const { phase, messages, projects, files, chatFiles, query, problem } = view
    if (phase === 'idle') return { kind: 'idle', words: '' }
    if (phase === 'searching') return { kind: 'searching', words: 'Searching.' }
    if (phase === 'failed') return { kind: 'failed', words: failed(problem?.text ?? '') }
    const count = rows.filter(row => row.kind === 'bot' || row.kind === 'conversation').length +
        messages.rows.length + projects.total + files.total + chatFiles.total
    const looked = messages.indexed ? '' : ` Searched your newest ${messages.looked.toLocaleString()} messages.`
    if (count) return { kind: 'found', words: (messages.older ? 'More than ' : '') + counted(count) + looked }
    const none = `No results for "${query.trim()}"`
    if (filterChips(view.filters).length) return { kind: 'filtered', words: none + ' with these filters.' + looked }
    return { kind: 'nothing', words: none + '.' + looked }
}
