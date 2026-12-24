// Contract v1 conversation actions: summary, context, and reactions. Search has a module of its own.
// Screens already read these shapes. Wire payloads stay in this module.

import type { Reaction, Thread } from './client.ts'
import { projectThread } from './view.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const reactionKeys = new Set(['love', 'good', 'bad', 'laugh', 'emphasis', 'question'])

export class ConversationProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ConversationProblem'
    }
}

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

export function reactionKeyOf(args: Record<string, unknown>): string {
    const value = typeof args.reaction === 'string' ? args.reaction : typeof args.key === 'string' ? args.key : ''
    if (!reactionKeys.has(value)) throw new ConversationProblem('Choose a reaction first.')
    return value
}

export function removeReactionOf(args: Record<string, unknown>): boolean {
    return args.remove === true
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

function readReaction(value: unknown): Reaction {
    const record = recordOf(value, 'reaction')
    const key = textField(record, 'key')
    if (!reactionKeys.has(key)) throw new ConversationProblem('The server’s reactions could not be read.')
    const count = intOf(record.count, 'The server’s reactions could not be read.')
    if (count < 0) throw new ConversationProblem('The server’s reactions could not be read.')
    return { key, count, mine: record.mine === true }
}

export function uuidArg(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ConversationProblem(missing)
    }
    return value
}

export function uuidField(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ConversationProblem('The server’s search could not be read.')
    }
    return value
}

export function textField(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new ConversationProblem('The server’s answer could not be read.')
    return value
}

export function intOf(value: unknown, problem: string): number {
    if (typeof value === 'number' && Number.isInteger(value)) return value
    if (typeof value === 'string' && /^-?(?:0|[1-9]\d*)$/.test(value.trim())) return Number(value)
    throw new ConversationProblem(problem)
}

export function recordOf(value: unknown, label: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new ConversationProblem(`The server’s ${label} could not be read.`)
    }
    return value as Record<string, unknown>
}
