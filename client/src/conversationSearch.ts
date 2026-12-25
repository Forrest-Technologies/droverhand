// One person's search over every conversation: the words, the filters, the answers and the recent searches.
// It draws nothing. What a person looks for stays in memory: never logged, never stored on the device.
import { failure, type Request, type Thread } from './client.ts'
import { ApiError } from './http.ts'
import type {
    ConversationFileHit, Found, ProjectFileHit, ProjectHit, SearchArgs, SearchCursor, SearchHit, SearchResults, SearchSection,
} from './search.ts'
import { recentShown, type RecentSearch } from './recentSearchHandlers.ts'
import { filterArgs, noFilters, type SearchFilters } from './searchFilters.ts'
import { stripMarkdown, wordsToFind } from './snippet.ts'

type Page = { loading: boolean; problem: string }
export type MessagePages = Page & { rows: SearchHit[]; older?: SearchCursor; indexed: boolean; looked: number }
export type FoundPages<Row> = Page & Found<Row>
export type SearchView = {
    /** The search has taken the place of the chats. */
    open: boolean
    /** The filters are on the screen. */
    panel: boolean
    query: string
    filters: SearchFilters
    phase: 'idle' | 'searching' | 'answered' | 'failed'
    /** `again` is false when the same search would be refused again. */
    problem?: { text: string; again: boolean }
    messages: MessagePages
    projects: FoundPages<ProjectHit>
    files: FoundPages<ProjectFileHit>
    chatFiles: FoundPages<ConversationFileHit>
    /** Every recent search that is known. `shownRecents` says which ones are on the screen. */
    recent: RecentSearch[]
    recentAll: boolean
    /** The server has more than are known here. */
    recentMore: boolean
    recentPage: Page
    recentProblem?: { text: string; retry: () => void }
    /** The message result that is being opened, and the row that was opened last. */
    opening?: string
    openProblem?: { text: string; hit: SearchHit }
    opened?: string
}
export type SearchHost = {
    request: Request
    changed: () => void
    /** Runs later and returns how to cancel it. */
    later: (run: () => void, delay: number) => () => void
    now: () => number
}

/** The wait after a key press, in milliseconds. */
export const searchPause = 300
/** An answer that stood this long was what the person looked for. */
export const settledAfter = 2000

const page: Page = { loading: false, problem: '' }
const nothing = {
    problem: undefined,
    messages: { ...page, rows: [], indexed: true, looked: 0 } as MessagePages,
    projects: { ...page, rows: [], total: 0 } as FoundPages<ProjectHit>,
    files: { ...page, rows: [], total: 0 } as FoundPages<ProjectFileHit>,
    chatFiles: { ...page, rows: [], total: 0 } as FoundPages<ConversationFileHit>,
    opening: undefined, openProblem: undefined, opened: undefined,
}
const start: SearchView = { ...nothing, open: false, panel: false, query: '', filters: noFilters, phase: 'idle',
    recent: [], recentAll: false, recentMore: false, recentPage: page }

export const messageKey = (hit: SearchHit) => 'message:' + hit.messageId
export const projectKey = (hit: ProjectHit) => 'project:' + hit.projectId
export const fileKey = (hit: ProjectFileHit) => 'file:' + hit.fileId
export const chatFileKey = (hit: ConversationFileHit) => 'chat-file:' + hit.fileId
export const recentKey = (row: RecentSearch) => 'recent:' + row.id

const same = (left: string, right: string) => left.trim().toLowerCase() === right.trim().toLowerCase()

export const shownRecents = ({ recent, recentAll }: SearchView) => recentAll ? recent : recent.slice(0, recentShown)
export const hiddenRecents = ({ recent, recentAll, recentMore }: SearchView) =>
    !recentAll && (recentMore || recent.length > recentShown)

export type ConversationSearch = ReturnType<typeof createConversationSearch>

export function createConversationSearch({ request, changed, later, now }: SearchHost) {
    let view = start
    // Every new question makes the answers to the ones before it stale.
    let asked = 0
    let args: SearchArgs | undefined
    let opening = 0
    let wait: (() => void) | undefined
    let settled: (() => void) | undefined
    // The server lets one person run two searches, and goes on with one that nobody waits for. So they go one by one.
    let lane: Promise<unknown> = Promise.resolve()
    let recents: Promise<unknown> = Promise.resolve()
    let recentLoad: 'needed' | 'loading' | 'held' = 'needed'
    let cleared = 0
    // Removed here, and perhaps still in an answer that was on its way.
    const gone = new Set<string>()
    let life = 0

    function set(change: Partial<SearchView>) {
        view = { ...view, ...change }
        changed()
    }
    function cancel() {
        wait?.()
        settled?.()
        wait = settled = undefined
    }
    /** Runs when the searches before it have ended, and not at all once something else was asked. */
    function inTurn<Result>(run: () => Promise<Result>): Promise<Result | undefined> {
        const turn = asked
        const result = lane.then(() => turn === asked ? run() : undefined)
        lane = result.catch(() => undefined)
        return result
    }

    function ask(delay: number, change: Partial<SearchView> = {}) {
        cancel()
        asked++
        opening++
        const words = (change.query ?? view.query).trim()
        set({ ...nothing, ...change, phase: words ? 'searching' : 'idle' })
        if (!words) return
        if (delay) wait = later(search, delay)
        else search()
    }
    function search() {
        cancel()
        const turn = asked
        const question = args = { query: view.query.trim(), ...filterArgs(view.filters, now()) }
        inTurn(() => request<SearchResults>('search', question)).then(answer => {
            if (turn !== asked || !answer) return
            const { hits, older, indexed, window, projects, files, chatFiles } = answer
            set({
                phase: 'answered',
                messages: { ...page, rows: hits, older, indexed, looked: window },
                projects: { ...page, rows: [], total: 0, ...projects },
                files: { ...page, rows: [], total: 0, ...files },
                chatFiles: { ...page, rows: [], total: 0, ...chatFiles },
            })
            settled = later(() => record(question.query), settledAfter)
        }).catch(error => {
            if (turn !== asked) return
            set({ phase: 'failed', problem: { text: failure(error), again: !(error instanceof ApiError && error.status === 400) } })
        })
    }

    async function older() {
        const { messages } = view
        if (!args || !messages.older || messages.loading) return
        const turn = asked
        const question = { ...args, before: messages.older }
        const show = (change: Partial<MessagePages>) => set({ messages: { ...view.messages, ...change } })
        show({ loading: true, problem: '' })
        try {
            const answer = await inTurn(() => request<SearchResults>('search', question))
            if (turn !== asked || !answer) return
            const known = new Set(messages.rows.map(messageKey))
            const added = answer.hits.filter(hit => !known.has(messageKey(hit)))
            show({ loading: false, rows: [...messages.rows, ...added], older: answer.older, looked: messages.looked + answer.window })
            return added.length ? messageKey(added[0]) : undefined
        } catch (error) {
            if (turn === asked) show({ loading: false, problem: failure(error) })
        }
    }
    const moreProjects = () => more('projects', 'projects', projectKey)
    const moreFiles = () => more('files', 'project-files', fileKey)
    const moreChatFiles = () => more('chatFiles', 'conversation-files', chatFileKey)
    async function more<Part extends 'projects' | 'files' | 'chatFiles'>(
        part: Part, section: SearchSection, key: (row: SearchView[Part]['rows'][number]) => string,
    ) {
        type Row = SearchView[Part]['rows'][number]
        const held = view[part] as FoundPages<Row>
        if (!args || held.loading || held.rows.length >= held.total) return
        const turn = asked
        const question = section === 'conversation-files'
            ? { ...args, before: undefined, more: section, skip: held.rows.length }
            : { query: args.query, project: args.project, more: section, skip: held.rows.length }
        const show = (change: Partial<FoundPages<Row>>) => set({ [part]: { ...view[part], ...change } })
        show({ loading: true, problem: '' })
        try {
            const answer = await inTurn(() => request<SearchResults>('search', question))
            const found = answer?.[part] as Found<Row> | undefined
            if (turn !== asked) return
            const known = new Set(held.rows.map(key))
            const added = found?.rows.filter(row => !known.has(key(row))) ?? []
            const rows = [...held.rows, ...added]
            // A page with nothing new ends the section, whatever the total says.
            show({ loading: false, rows, total: added.length ? found!.total : rows.length })
            return added.length ? key(added[0]) : undefined
        } catch (error) {
            if (turn === asked) show({ loading: false, problem: failure(error) })
        }
    }

    /** One change of the recent searches after the other, in the order a person made them. */
    function inOrder<Result>(run: () => Promise<Result>) {
        const result = recents.then(run)
        recents = result.catch(() => undefined)
        return result
    }
    const newest = (rows: RecentSearch[]) => rows.filter((row, at) =>
        !gone.has(row.id) && rows.findIndex(other => same(other.query, row.query)) === at)
    function loadRecents() {
        if (recentLoad !== 'needed') return
        recentLoad = 'loading'
        const [mine, era] = [life, cleared]
        request<RecentSearch[]>('recentSearches').then(rows => {
            if (mine !== life) return
            recentLoad = 'held'
            if (era === cleared) set({ recent: newest([...view.recent, ...rows]), recentMore: rows.length > recentShown })
        }, () => {
            // They are a convenience: the next focus asks again.
            if (mine === life) recentLoad = 'needed'
        })
    }
    /** Shows every search that the server keeps. The answer is the first row that was not on the screen. */
    async function showAllRecents() {
        if (view.recentAll || view.recentPage.loading) return
        const [mine, era] = [life, cleared]
        const over = () => mine !== life || era !== cleared || !view.recentPage.loading
        set({ recentPage: { loading: true, problem: '' } })
        try {
            const rows = await inOrder(() => request<RecentSearch[]>('recentSearches', { all: true }))
            if (over()) return
            const seen = new Set(shownRecents(view).map(row => row.id))
            const recent = newest(rows)
            set({ recent, recentAll: true, recentMore: false, recentPage: page })
            const first = recent.find(row => !seen.has(row.id))
            return first && recentKey(first)
        } catch (error) {
            if (!over()) set({ recentPage: { loading: false, problem: failure(error) } })
        }
    }
    function record(query = view.query) {
        settled?.()
        settled = undefined
        const words = query.trim()
        if (!words || (view.recent[0] && same(view.recent[0].query, words))) return
        const [mine, era] = [life, cleared]
        inOrder(() => request<RecentSearch>('recordSearch', { query: words })).then(row => {
            if (mine === life && era === cleared) set({ recent: newest([row, ...view.recent]) })
        }, () => {})
    }
    function removeRecent(row: RecentSearch) {
        const at = view.recent.findIndex(other => other.id === row.id)
        if (at < 0) return
        const [mine, era] = [life, cleared]
        gone.add(row.id)
        set({ recent: view.recent.filter(other => other.id !== row.id), recentProblem: undefined })
        inOrder(() => request('removeRecentSearch', { id: row.id })).catch(error => {
            if (error instanceof ApiError && error.status === 404) return
            gone.delete(row.id)
            if (mine !== life || era !== cleared) return
            set({
                recent: newest([...view.recent.slice(0, at), row, ...view.recent.slice(at)]),
                recentProblem: { text: 'DroverHand could not remove that search. ' + failure(error), retry: () => removeRecent(row) },
            })
        })
    }
    function clearRecents() {
        const { recent: held, recentMore } = view
        const mine = life
        cleared++
        set({ recent: [], recentAll: false, recentMore: false, recentPage: page, recentProblem: undefined })
        inOrder(() => request('clearRecentSearches')).catch(error => {
            if (mine !== life) return
            set({
                recent: newest([...view.recent, ...held]),
                recentMore,
                recentProblem: { text: 'DroverHand could not clear recent searches. ' + failure(error), retry: clearRecents },
            })
        })
    }

    /** Reads the conversation of a result. The answer is where to land, and nothing when the person has moved on. */
    async function openMessage(hit: SearchHit) {
        const turn = ++opening
        const words = wordsToFind(view.query, stripMarkdown(hit.snippet, hit.matches))
        record()
        set({ opening: messageKey(hit), openProblem: undefined })
        try {
            const thread = await request<Thread>('thread', { thread: hit.threadId })
            if (turn !== opening) return
            set({ opening: undefined, opened: messageKey(hit) })
            return { thread, message: hit.messageId, words }
        } catch (error) {
            if (turn === opening) set({ opening: undefined, openProblem: { text: failure(error), hit } })
        }
    }

    return {
        get view() { return view },
        /** Opens the search. The recent searches come with it. */
        open() {
            loadRecents()
            if (!view.open) set({ open: true })
        },
        /** Leaves the search with nothing of it left but the recent searches. */
        close() {
            ask(0, { open: false, panel: false, query: '', filters: noFilters,
                recentAll: false, recentPage: page, recentProblem: undefined })
        },
        type(query: string) {
            if (query.trim() === view.query.trim()) return set({ query, open: true })
            ask(searchPause, { query, open: true })
        },
        /** Enter: no more waiting, and the words are worth keeping. */
        submit() {
            if (wait) search()
            else if (view.phase === 'failed') ask(0)
            record()
        },
        searchFor(query: string) {
            ask(0, { query, open: true })
            record()
        },
        clearWords() {
            ask(0, { query: '' })
        },
        showFilters: (panel: boolean) => set({ panel, open: true }),
        filter: (filters: SearchFilters) => ask(searchPause, { filters }),
        clearFilters: () => ask(0, { filters: noFilters }),
        retry: () => ask(0),
        older, moreProjects, moreFiles, moreChatFiles, showAllRecents, removeRecent, clearRecents, openMessage,
        /** A bot, a conversation, a project or a file was opened from the results. */
        chose(key: string) {
            opening++
            record()
            set({ opened: key, opening: undefined, openProblem: undefined })
        },
        reset() {
            cancel()
            asked++
            opening++
            life++
            recentLoad = 'needed'
            view = start
            changed()
        },
    }
}
