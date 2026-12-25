// Search over every conversation: what is asked, and what comes back. Wire payloads stay in this module.
import { ConversationProblem, intOf, recordOf, textField, uuidArg, uuidField } from './conversation.ts'

export type Mark = { start: number; length: number }
/** Goes back to the server as it came. */
export type SearchCursor = { sentAt: string; messageId: string; rank?: number }
export type SearchHit = {
    messageId: string
    threadId: string
    botId: string
    botName: string
    threadTitle?: string
    inMainConversation: boolean
    fromBot: boolean
    sentAt: string
    snippet: string
    matches: Mark[]
    /** The conversation is work that another bot handed over. */
    delegated: boolean
    rootBotId?: string
}
export type ProjectHit = { projectId: string; name: string }
export type ProjectFileHit = { fileId: string; projectId: string; projectName: string; fileName: string; sizeBytes: number }
export type ConversationFileHit = {
    fileId: string
    threadId: string
    messageId: string
    botId: string
    botName: string
    fileName: string
    sizeBytes: number
    sharedAt: string
    inMainConversation: boolean
}
export type Found<Row> = { rows: Row[]; total: number }
export type SearchResults = {
    hits: SearchHit[]
    older?: SearchCursor
    /** False while the server still reads old messages into its index. `window` is then how many it looked at. */
    indexed: boolean
    window: number
    projects?: Found<ProjectHit>
    files?: Found<ProjectFileHit>
    chatFiles?: Found<ConversationFileHit>
}
export type SearchSender = 'Person' | 'Bot'
export type SearchSection = 'projects' | 'project-files' | 'conversation-files'
export type SearchArgs = {
    query: string
    mine?: boolean
    bots?: string[]
    project?: string
    since?: string
    until?: string
    from?: SearchSender
    before?: SearchCursor
    more?: SearchSection
    skip?: number
}

const unreadable = 'The server’s search could not be read.'

/** The server says how long a search may be, so its refusal is the one a person reads. */
export function searchWords(value: unknown) {
    const words = typeof value === 'string' ? value.trim() : ''
    if (!words) throw new ConversationProblem('Say what to look for.')
    return words
}

export function searchBody(args: Record<string, unknown>) {
    const { bots, project, since, until, from, more, skip } = args as Partial<SearchArgs>
    const fields = {
        before: cursorArg(args.before),
        botIds: bots?.length ? bots.map(bot => uuidArg(bot, 'Choose a bot first.')) : undefined,
        projectId: project === undefined ? undefined : uuidArg(project, 'Choose a project first.'),
        since, until, from, more, skip,
    }
    return {
        query: searchWords(args.query),
        mineOnly: args.mine === true,
        ...Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined)),
    }
}

function cursorArg(value: unknown): SearchCursor | undefined {
    if (value == null) return
    try {
        return readCursor(value)
    } catch {
        throw new ConversationProblem('The search could not continue from that place.')
    }
}

export function readSearchResults(value: unknown): SearchResults {
    const record = recordOf(value, 'search')
    if (!Array.isArray(record.hits)) throw new ConversationProblem(unreadable)
    return {
        hits: record.hits.map(readHit),
        older: record.older == null ? undefined : readCursor(record.older),
        indexed: record.indexed !== false,
        window: record.window == null ? 0 : intOf(record.window, unreadable),
        projects: readFound(record.projects, record.projectTotal, readProject),
        files: readFound(record.projectFiles, record.projectFileTotal, readFile),
        chatFiles: readFound(record.conversationFiles, record.conversationFileTotal, readChatFile),
    }
}

function readFound<Row>(rows: unknown, total: unknown, read: (row: unknown) => Row): Found<Row> | undefined {
    if (!Array.isArray(rows)) return
    return { rows: rows.map(read), total: total == null ? rows.length : intOf(total, unreadable) }
}

function readHit(value: unknown): SearchHit {
    const record = recordOf(value, 'search')
    const snippet = typeof record.snippet === 'string' ? record.snippet : ''
    const hit: SearchHit = {
        messageId: uuidField(record, 'messageId'),
        threadId: uuidField(record, 'threadId'),
        botId: uuidField(record, 'botId'),
        botName: textField(record, 'botName'),
        inMainConversation: record.inMainConversation === true,
        fromBot: record.fromBot === true,
        sentAt: textField(record, 'sentAt'),
        snippet,
        matches: readMarks(record.matches, snippet.length),
        delegated: record.origin === 'delegation',
    }
    if (typeof record.threadTitle === 'string' && record.threadTitle) hit.threadTitle = record.threadTitle
    if (typeof record.rootBotId === 'string') hit.rootBotId = uuidField(record, 'rootBotId')
    return hit
}

function readMarks(value: unknown, end: number): Mark[] {
    if (!Array.isArray(value)) return []
    return value.map(mark => {
        const record = recordOf(mark, 'search')
        return { start: intOf(record.start, unreadable), length: intOf(record.length, unreadable) }
    }).filter(({ start, length }) => start >= 0 && length > 0 && start + length <= end)
}

function readCursor(value: unknown): SearchCursor {
    const record = recordOf(value, 'search')
    const cursor: SearchCursor = { sentAt: textField(record, 'sentAt'), messageId: uuidField(record, 'messageId') }
    if (typeof record.rank === 'number') cursor.rank = record.rank
    return cursor
}

function readProject(value: unknown): ProjectHit {
    const record = recordOf(value, 'search')
    return { projectId: uuidField(record, 'projectId'), name: textField(record, 'name') }
}

function readFile(value: unknown): ProjectFileHit {
    const record = recordOf(value, 'search')
    return {
        fileId: uuidField(record, 'fileId'),
        projectId: uuidField(record, 'projectId'),
        projectName: textField(record, 'projectName'),
        fileName: textField(record, 'fileName'),
        sizeBytes: intOf(record.sizeBytes, unreadable),
    }
}

function readChatFile(value: unknown): ConversationFileHit {
    const record = recordOf(value, 'search')
    if (typeof record.inMainConversation !== 'boolean') throw new ConversationProblem(unreadable)
    return {
        fileId: uuidField(record, 'fileId'),
        threadId: uuidField(record, 'threadId'),
        messageId: uuidField(record, 'messageId'),
        botId: uuidField(record, 'botId'),
        botName: textField(record, 'botName'),
        fileName: textField(record, 'fileName'),
        sizeBytes: intOf(record.sizeBytes, unreadable),
        sharedAt: textField(record, 'sharedAt'),
        inMainConversation: record.inMainConversation,
    }
}
