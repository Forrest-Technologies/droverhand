// Contract v1 memory models: the chat and the embedding model a memory service reaches through this
// server. Only the server owner gets an answer. It is projected field by field, so nothing the client
// did not ask for reaches a screen.

import type { Connection } from './client.ts'
import { makesEmbeddings } from './modelCatalog.ts'

export class MemoryModelsProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'MemoryModelsProblem'
    }
}

export const memoryUses = ['chat', 'embedding'] as const
export type MemoryUse = (typeof memoryUses)[number]

export type MemoryModel = {
    spaceId: string
    /** Null when the server owner no longer administers the space the model was chosen in. */
    spaceName: string | null
    /** Null when the connection was removed or the model was turned off. */
    connectionId: string | null
    connectionName: string | null
    model: string
    dimensions: number | null
    ready: boolean
}

export type MemoryModels = {
    /** This server has an address of its own for a memory service to call. */
    listening: boolean
    chat: MemoryModel | null
    embedding: MemoryModel | null
}

/** What a choice came to: saved, or a change the person has to agree to first. */
export type MemoryModelSaved = { models: MemoryModels } | { confirm: string }

export const memoryPrivacy =
    'Private chats from every space on this server will be sent to the provider you choose here.'
export const memoryKeys = 'Memory never gets your API key.'
export const noMemoryAddress =
    'Memory isn’t set up on this server yet, so nothing uses these models.'
export const notServerOwner =
    'Only the server owner can choose memory models, and only on a server that allows memory.'

export const memoryUseWords: Record<MemoryUse, { title: string; job: string; none: string; missing: string }> = {
    chat: {
        title: 'Chat model',
        job: 'Reads conversations and picks out what to remember.',
        none: 'has no connection with an API key. Add one in Connections first.',
        missing: 'No chat model chosen. Memory can’t learn anything new until you choose one.',
    },
    embedding: {
        title: 'Embedding model',
        job: 'Looks up memories by meaning.',
        none: 'has no connection that can make embeddings. Add an OpenAI connection or a compatible endpoint in Connections first.',
        missing: 'No embedding model chosen. Memory can’t save or find anything until you choose one.',
    },
}

/** Why memory cannot use this model now, or nothing when it can. */
export function memoryModelProblem(use: MemoryUse, chosen: MemoryModel | null): string | undefined {
    if (!chosen) return memoryUseWords[use].missing
    if (chosen.ready) return
    if (!chosen.spaceName) return 'You no longer manage the space this model came from. Choose another model.'
    if (!chosen.connectionId) return 'This model was turned off or its connection was removed. Choose a model to use memory again.'
    return `The connection ${chosen.connectionName ?? ''} is turned off. Turn it on or choose another model.`.replace('  ', ' ')
}

/** A plan sign-in belongs to one person, so it is not offered for the whole server. */
export function memoryConnections(connections: Connection[], use: MemoryUse): Connection[] {
    return connections.filter((item) => !item.kind.endsWith('_signin') && item.status !== 'disabled'
        && (use === 'chat' || makesEmbeddings(item.kind)))
}

export function memoryUseOf(value: unknown): MemoryUse {
    if (value === 'chat' || value === 'embedding') return value
    throw new MemoryModelsProblem('Choose the chat model or the embedding model.')
}

export function readMemoryModels(value: unknown): MemoryModels {
    const record = objectOf(value)
    if (typeof record.listening !== 'boolean') throw unreadable()
    return {
        listening: record.listening,
        chat: readMemoryModel(record.chat),
        embedding: readMemoryModel(record.embedding),
    }
}

function readMemoryModel(value: unknown): MemoryModel | null {
    if (value === null) return null
    const record = objectOf(value)
    const { spaceId, model, ready } = record
    if (typeof spaceId !== 'string' || typeof model !== 'string' || !model || typeof ready !== 'boolean') throw unreadable()
    return {
        spaceId,
        spaceName: optional(record.spaceName),
        connectionId: optional(record.connectionId),
        connectionName: optional(record.connectionName),
        model,
        dimensions: sizeOf(record.dimensions),
        ready,
    }
}

function optional(value: unknown): string | null {
    return typeof value === 'string' && value ? value : null
}

function sizeOf(value: unknown): number | null {
    if (value == null) return null
    const size = typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value
    if (typeof size !== 'number' || !Number.isInteger(size) || size < 1) throw unreadable()
    return size
}

function objectOf(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function unreadable(): MemoryModelsProblem {
    return new MemoryModelsProblem('The server’s memory models could not be read.')
}
