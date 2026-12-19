// Contract v1 conversation actions: search, summary, context, and reactions.
// Screens already read these shapes. Wire payloads stay in this module.

import type { Reaction, Thread } from './client.ts'
import { projectThread } from './view.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const reactionKeys = new Set(['love', 'good', 'bad', 'laugh', 'emphasis', 'question'])

/** The longest search the server accepts, in characters. */
export const searchQueryLimit = 200

export class ConversationProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ConversationProblem'
    }
}

export type SearchCursor = { sentAt: string; messageId: string }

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
}

export type SearchResults = { hits: SearchHit[]; older?: SearchCursor }

export type ConversationSummaryView = {
    text?: string
    messagesCovered: number
    updatedAt?: string
    serverWrites: boolean
}

export function threadIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.thread, 'Choose a conversation first.')
}

export function messageIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.message, 'Choose a message first.')
}

export function searchQueryOf(args: Record<string, unknown>): string {
    if (typeof args.query !== 'string') throw new ConversationProblem('Say what to look for.')
    const words = args.query.trim()
    if (!words) throw new ConversationProblem('Say what to look for.')
    if (words.length > searchQueryLimit) {
        throw new ConversationProblem(`Search for at most ${searchQueryLimit} characters.`)
    }
    return words
}

export function mineOnlyOf(args: Record<string, unknown>): boolean {
    return args.mine === true
}

export function searchCursorOf(args: Record<string, unknown>): SearchCursor | undefined {
    if (args.before == null) return undefined
    if (!args.before || typeof args.before !== 'object' || Array.isArray(args.before)) {
        throw new ConversationProblem('The search could not continue from that place.')
    }
    const cursor = args.before as Record<string, unknown>
    const sentAt = typeof cursor.sentAt === 'string' ? cursor.sentAt : ''
    const messageId = typeof cursor.messageId === 'string' ? cursor.messageId : ''
    if (!sentAt || !uuidPattern.test(messageId) || messageId === emptyId) {
        throw new ConversationProblem('The search could not continue from that place.')
    }
    return { sentAt, messageId }
}

export function reactionKeyOf(args: Record<string, unknown>): string {
    const value = typeof args.reaction === 'string' ? args.reaction : typeof args.key === 'string' ? args.key : ''
    if (!reactionKeys.has(value)) throw new ConversationProblem('Choose a reaction first.')
    return value
}

export function removeReactionOf(args: Record<string, unknown>): boolean {
    return args.remove === true
}

export function readSearchResults(value: unknown): SearchResults {
    const record = recordOf(value, 'search')
    if (!Array.isArray(record.hits)) throw new ConversationProblem('The server’s search could not be read.')
    const results: SearchResults = { hits: record.hits.map(readHit) }
    if (record.older != null) results.older = readCursor(record.older)
    return results
}

export function readSummary(value: unknown): ConversationSummaryView {
    const record = recordOf(value, 'summary')
    const summary: ConversationSummaryView = {
        messagesCovered: intOf(record.messagesCovered, 'The server’s summary could not be read.'),
        serverWrites: record.serverWrites !== false,
    }
    if (typeof record.text === 'string') summary.text = record.text
    if (typeof record.updatedAt === 'string' && record.updatedAt) summary.updatedAt = record.updatedAt
    return summary
}

export function readThread(value: unknown): Thread {
    try {
        return projectThread(value)
    } catch {
        throw new ConversationProblem('The server’s conversation could not be read.')
    }
}

export function readReactions(value: unknown): Reaction[] {
    if (!Array.isArray(value)) throw new ConversationProblem('The server’s reactions could not be read.')
    return value.map(readReaction)
}

function readHit(value: unknown): SearchHit {
    const record = recordOf(value, 'search')
    const hit: SearchHit = {
        messageId: uuidField(record, 'messageId'),
        threadId: uuidField(record, 'threadId'),
        botId: uuidField(record, 'botId'),
        botName: textField(record, 'botName'),
        inMainConversation: record.inMainConversation === true,
        fromBot: record.fromBot === true,
        sentAt: textField(record, 'sentAt'),
        snippet: typeof record.snippet === 'string' ? record.snippet : '',
    }
    if (typeof record.threadTitle === 'string' && record.threadTitle) hit.threadTitle = record.threadTitle
    return hit
}

function readCursor(value: unknown): SearchCursor {
    const record = recordOf(value, 'search')
    return {
        sentAt: textField(record, 'sentAt'),
        messageId: uuidField(record, 'messageId'),
    }
}

function readReaction(value: unknown): Reaction {
    const record = recordOf(value, 'reaction')
    const key = textField(record, 'key')
    if (!reactionKeys.has(key)) throw new ConversationProblem('The server’s reactions could not be read.')
    const count = intOf(record.count, 'The server’s reactions could not be read.')
    if (count < 0) throw new ConversationProblem('The server’s reactions could not be read.')
    return { key, count, mine: record.mine === true }
}

function uuidArg(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ConversationProblem(missing)
    }
    return value
}

function uuidField(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ConversationProblem('The server’s search could not be read.')
    }
    return value
}

function textField(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new ConversationProblem('The server’s answer could not be read.')
    return value
}

function intOf(value: unknown, problem: string): number {
    if (typeof value === 'number' && Number.isInteger(value)) return value
    if (typeof value === 'string' && /^-?(?:0|[1-9]\d*)$/.test(value.trim())) return Number(value)
    throw new ConversationProblem(problem)
}

function recordOf(value: unknown, label: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new ConversationProblem(`The server’s ${label} could not be read.`)
    }
    return value as Record<string, unknown>
}
