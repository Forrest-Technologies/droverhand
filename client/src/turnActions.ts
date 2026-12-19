// Contract v1 conversation turns: rewrite, resend, regenerate, delete, restore, show a
// version, retry a failed run, and steer a queued message. Screens already read these
// shapes. Wire payloads stay in this module.

import type { Message } from './client.ts'
import { readRunSummary, type RunSummaryView } from './runDetail.ts'
import { projectMessage } from './view.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class TurnProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'TurnProblem'
    }
}

export type RemovedTurn = { ids: string[]; undoUntil: string | null }

export function threadIdOf(args: Record<string, unknown>): string {
    return idOf(args.thread, 'Choose a conversation first.')
}

export function messageIdOf(args: Record<string, unknown>): string {
    return idOf(args.message, 'Choose a message first.')
}

export function runIdOf(args: Record<string, unknown>): string {
    return idOf(args.run, 'Choose a run first.')
}

export function textOf(args: Record<string, unknown>): string {
    if (typeof args.text !== 'string') throw new TurnProblem('Write the message first.')
    return args.text
}

export function wasOf(args: Record<string, unknown>): string | undefined {
    if (args.was === undefined || args.was === null) return undefined
    if (typeof args.was !== 'string') throw new TurnProblem('The earlier text could not be read.')
    return args.was
}

export function readStartedRun(value: unknown): string {
    const record = objectOf(value, 'The server’s message could not be read.')
    const run = record.run
    if (!run || typeof run !== 'object' || Array.isArray(run)) {
        throw new TurnProblem('The server’s message could not be read.')
    }
    const id = (run as { id?: unknown }).id
    if (typeof id !== 'string' || !isUuid(id)) throw new TurnProblem('The server’s message could not be read.')
    return id
}

export function readTurnMessage(value: unknown, userId: string): Message {
    try {
        return projectMessage(value, userId)
    } catch {
        throw new TurnProblem('The server’s message could not be read.')
    }
}

/** The live rewrite answer can omit the run principal. The server only rewrites a reply written for the caller. */
export function readRewrittenMessage(value: unknown, userId: string): Message {
    const message = readTurnMessage(value, userId)
    if (message.owned || !userId || message.role !== 'assistant') return message
    if (!value || typeof value !== 'object' || Array.isArray(value)) return message
    const principal = (value as { runPrincipalUserId?: unknown }).runPrincipalUserId
    if (principal == null || principal === '') return { ...message, owned: true }
    return message
}

export function readRemoved(value: unknown): RemovedTurn {
    const record = objectOf(value, 'The server’s deletion could not be read.')
    if (!Array.isArray(record.ids)) throw new TurnProblem('The server’s deletion could not be read.')
    const ids = record.ids.map((item) => {
        if (typeof item !== 'string' || !isUuid(item)) throw new TurnProblem('The server’s deletion could not be read.')
        return item
    })
    if (record.undoUntil === null) return { ids, undoUntil: null }
    if (typeof record.undoUntil !== 'string' || !record.undoUntil) {
        throw new TurnProblem('The server’s deletion could not be read.')
    }
    return { ids, undoUntil: record.undoUntil }
}

export function readRetriedRun(value: unknown): RunSummaryView {
    return readRunSummary(value)
}

function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !isUuid(value)) throw new TurnProblem(missing)
    return value
}

function isUuid(value: string): boolean {
    return uuidPattern.test(value) && value !== emptyId
}

function objectOf(value: unknown, problem: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new TurnProblem(problem)
    return value as Record<string, unknown>
}
