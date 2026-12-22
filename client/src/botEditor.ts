// Contract v1 editor lookups: model connections, a connection's catalog, space approvals, and bot-default locks.
// Secrets never appear on a connection. Approvals are projected into the Policy shape Crew and Preferences already read.

import type { Policy } from './approvals.ts'
import type { ModelInfo } from './catalog.ts'
import type { Connection } from './client.ts'
import { type DefinitionLocks, DefinitionProblem, readLocks } from './botDefinition.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

const approvalWords: Record<string, { title: string; detail: string }> = {
    writes: {
        title: 'Ask before anything that writes',
        detail: "A tool set to Ask never runs without a person's approval. Tools that change something start at Ask.",
    },
    risky: {
        title: 'Ask before risky actions',
        detail:
            "A tool set to Ask runs without asking, unless it sends or posts outside the space, costs money, deletes, uses the bot's computer, or sets up routines or rules. Routines and delegated work run the rest with nobody present.",
    },
    never: {
        title: 'Never ask',
        detail:
            "A tool set to Ask runs without asking, also in routines and delegated work with nobody present. Rules that block or ask still apply, and making a bot, taking over a screen and typing a secret always ask.",
    },
}

const approvalOrder = ['writes', 'risky', 'never'] as const

export const approvalCopy = {
    job: 'Choose when bots in this space stop for a person before using a tool set to Ask. A bot can choose its own level in its editor.',
    lockLabel: 'Keep every bot at least this careful',
    lockAbout: "When this is off, a bot can choose a looser level of its own in its editor.",
    unchanged: 'Tools set to Off stay off, tools set to Allow run, and no rule changes.',
    memberNote: 'Owners and admins change the approval level. You can read it.',
}

export function newBotId(): string {
    const source = globalThis as { crypto?: { randomUUID?: () => string } }
    if (source.crypto?.randomUUID) return source.crypto.randomUUID()
    // Android's Hermes runtime has no crypto.randomUUID, so fall back to a random version-4 id: the id only has to be
    // unique, as the server works out the bot's id from it.
    return '00000000-0000-4000-8000-000000000000'.replace(/0/g, () => Math.floor(Math.random() * 16).toString(16))
}

export function connectionIdOf(args: Record<string, unknown>): string {
    const value = typeof args.connection === 'string' && args.connection ? args.connection : args.connectionId
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new DefinitionProblem('Choose a model connection of this space.')
    }
    return value
}

export function readConnections(value: unknown): Connection[] {
    if (!Array.isArray(value)) throw unreadable('connections')
    return value.map(readConnection)
}

export function readCatalog(value: unknown): ModelInfo[] {
    if (!Array.isArray(value)) throw unreadable('catalog')
    return value.map(readModel)
}

export function readApprovals(value: unknown): Policy {
    const record = objectOf(value, 'approvals')
    const level = text(record, 'level')
    const inForce = text(record, 'inForce')
    const locked = bool(record, 'locked')
    if (!Array.isArray(record.available) || record.available.some((item) => typeof item !== 'string')) {
        throw unreadable('available')
    }
    const available = record.available as string[]
    const levels = approvalOrder.map((item) => ({
        value: item,
        title: approvalWords[item]?.title ?? item,
        detail: approvalWords[item]?.detail ?? '',
        allowed: available.includes(item),
    }))
    const policy: Policy = {
        level,
        inForce,
        locked,
        levels,
        job: approvalCopy.job,
        lockLabel: approvalCopy.lockLabel,
        lockAbout: approvalCopy.lockAbout,
        unchanged: approvalCopy.unchanged,
        memberNote: approvalCopy.memberNote,
    }
    if (available.length < approvalOrder.length || inForce !== level) {
        const loosest = available.length > 0 ? available[available.length - 1] : 'writes'
        const title = approvalWords[loosest]?.title ?? loosest
        policy.floor = `This server does not let bots ask less than "${title}".`
    }
    return policy
}

export function locksFromDefaults(value: unknown): DefinitionLocks {
    const record = objectOf(value, 'bot defaults')
    const locks = readLocks(record.defaults)
    if (!locks) throw unreadable('bot defaults')
    return locks
}

function readConnection(value: unknown): Connection {
    const record = objectOf(value, 'connection')
    const connection: Connection = {
        id: text(record, 'id'),
        name: text(record, 'name'),
        kind: text(record, 'kind'),
        status: text(record, 'status'),
        hasKey: bool(record, 'hasKey'),
    }
    if (record.signIn && connection.kind.endsWith('_signin')) {
        connection.signInStatus = text(objectOf(record.signIn, 'sign-in'), 'status')
    }
    if (typeof record.defaultModel === 'string' && record.defaultModel) connection.defaultModel = record.defaultModel
    if (typeof record.lastCheckedAt === 'string' && record.lastCheckedAt) connection.lastCheckedAt = record.lastCheckedAt
    return connection
}

function readModel(value: unknown): ModelInfo {
    const record = objectOf(value, 'model')
    const capabilities = objectOf(record.capabilities, 'capabilities')
    const efforts = Array.isArray(capabilities.reasoningEfforts)
        ? capabilities.reasoningEfforts.filter((item): item is string => typeof item === 'string')
        : []
    const model: ModelInfo = {
        model: text(record, 'model'),
        displayName: text(record, 'displayName'),
        state: text(record, 'state'),
        lastSeenAt: text(record, 'lastSeenAt'),
        capabilities: {
            reasoningEfforts: efforts,
            streaming: capabilities.streaming === true,
            toolCalling: capabilities.toolCalling === true,
            structuredOutput: capabilities.structuredOutput === true,
            reasoning: capabilities.reasoning === true,
            vision: capabilities.vision === true,
            pdfInput: capabilities.pdfInput === true,
            webSearch: capabilities.webSearch === true,
            imageGeneration: capabilities.imageGeneration === true,
            speechToText: capabilities.speechToText === true,
            textToSpeech: capabilities.textToSpeech === true,
            realtimeVoice: capabilities.realtimeVoice === true,
        },
    }
    const contextSize = whole(capabilities.contextSize)
    const maxOutputSize = whole(capabilities.maxOutputSize)
    if (contextSize != null) model.capabilities.contextSize = contextSize
    if (maxOutputSize != null) model.capabilities.maxOutputSize = maxOutputSize
    if (typeof record.privacyMode === 'string' && record.privacyMode) model.privacyMode = record.privacyMode
    if (Array.isArray(record.operatorSet)) {
        model.operatorSet = record.operatorSet.filter((item): item is string => typeof item === 'string')
    }
    return model
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function bool(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function whole(value: unknown): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number' && Number.isInteger(value)) return value
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    return null
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
