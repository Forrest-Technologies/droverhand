// Contract v1 threads: GetThread, CreateThread, ListSideChats, DeleteSideChat, ForkConversation,
// and SetThreadProject. Screens already read Thread and SidePage. Paths use the session space.
// Ids in the request must be UUIDs.

import type { Thread } from './client.ts'
import { projectThread } from './view.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class ThreadProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ThreadProblem'
    }
}

export type SideChatCursor = { lastActivityAt: string; id: string }
export type SidePage = { chats: Thread[]; older?: SideChatCursor }

export function threadIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.thread, 'Choose a conversation first.')
}

export function botIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.bot, 'Choose a bot of this space.')
}

export function messageIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.message, 'Choose a message first.')
}

export function createTitleOf(args: Record<string, unknown>): string {
    if (typeof args.name !== 'string' || !args.name.trim()) throw new ThreadProblem('Name this chat first.')
    return args.name.trim()
}

export function createProjectIdOf(args: Record<string, unknown>): string | null {
    return optionalProjectId(args.project)
}

export function moveProjectIdOf(args: Record<string, unknown>): string | null {
    return optionalProjectId(args.project)
}

export function sideBeforeOf(args: Record<string, unknown>): SideChatCursor | undefined {
    const before = args.before
    if (before == null) return undefined
    if (!before || typeof before !== 'object' || Array.isArray(before)) {
        throw new ThreadProblem('The cursor is not one this list returned.')
    }
    const record = before as Record<string, unknown>
    const id = record.id
    const lastActivityAt = record.lastActivityAt
    if (typeof id !== 'string' || !isUuid(id) || typeof lastActivityAt !== 'string' || !lastActivityAt) {
        throw new ThreadProblem('The cursor is not one this list returned.')
    }
    return { lastActivityAt, id }
}

export function readThread(value: unknown): Thread {
    try {
        return projectThread(value)
    } catch {
        throw new ThreadProblem('The server’s thread could not be read.')
    }
}

export function readSidePage(value: unknown): SidePage {
    const record = objectOf(value, 'The server’s side chats could not be read.')
    if (!Array.isArray(record.chats)) throw new ThreadProblem('The server’s side chats could not be read.')
    const page: SidePage = { chats: record.chats.map(readThread) }
    if (record.older == null) return page
    const older = objectOf(record.older, 'The server’s side chats could not be read.')
    const id = older.id
    const lastActivityAt = older.lastActivityAt
    if (typeof id !== 'string' || !id || typeof lastActivityAt !== 'string' || !lastActivityAt) {
        throw new ThreadProblem('The server’s side chats could not be read.')
    }
    page.older = { lastActivityAt, id }
    return page
}

function optionalProjectId(value: unknown): string | null {
    if (value == null || value === '') return null
    return uuidArg(value, 'Choose a project of this space.')
}

function uuidArg(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !isUuid(value)) throw new ThreadProblem(missing)
    return value
}

function isUuid(value: string): boolean {
    return uuidPattern.test(value) && value !== emptyId
}

function objectOf(value: unknown, problem: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ThreadProblem(problem)
    return value as Record<string, unknown>
}
