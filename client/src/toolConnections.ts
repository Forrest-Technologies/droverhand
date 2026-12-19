// Contract v1 tool connections: project ToolConnectionSummary and ConnectionToolSummary
// into the Connections screen shapes. Credentials, URLs, schemas, and review snapshots stay off the screen.

import type { ConnectedTool, ToolSource } from './catalog.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class ToolConnectionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ToolConnectionProblem'
    }
}

export type { ConnectedTool, ToolSource }

export function connectionIdOf(args: Record<string, unknown>): string {
    const value = typeof args.connection === 'string' && args.connection ? args.connection : args.connectionId
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ToolConnectionProblem('Choose a tool connection of this space.')
    }
    return value
}

export function readToolConnections(value: unknown): ToolSource[] {
    if (!Array.isArray(value)) throw unreadable('tool connections')
    return value.map(readToolConnection)
}

export function readToolConnection(value: unknown): ToolSource {
    const record = objectOf(value, 'tool connection')
    const source: ToolSource = {
        id: idOf(record.id, 'id'),
        name: text(record, 'name'),
        status: text(record, 'status'),
        trust: text(record, 'trust'),
        protocolMode: text(record, 'protocolMode'),
        signInScope: typeof record.signInScope === 'string' && record.signInScope ? record.signInScope : 'space',
    }
    if (typeof record.lastListedAt === 'string' && record.lastListedAt) source.lastListedAt = record.lastListedAt
    return source
}

export function readListedConnectionTools(value: unknown): ConnectedTool[] {
    if (!Array.isArray(value)) throw unreadable('connection tools')
    return value.map(readListedConnectionTool)
}

export function readListedConnectionTool(value: unknown): ConnectedTool {
    const record = objectOf(value, 'tool')
    const tool: ConnectedTool = {
        id: idOf(record.id, 'id'),
        name: text(record, 'name'),
        state: text(record, 'state'),
        description: typeof record.description === 'string' ? record.description : '',
        sensitivity: text(record, 'sensitivity'),
        needsReview: record.needsReview === true,
    }
    if (typeof record.title === 'string' && record.title) tool.title = record.title
    return tool
}

function idOf(value: unknown, field: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable(field)
    return value
}

function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function unreadable(field: string): ToolConnectionProblem {
    return new ToolConnectionProblem(`The server’s ${field} could not be read.`)
}
