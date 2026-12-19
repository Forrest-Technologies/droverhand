// Contract v1 catalog refresh: project ModelRefreshResponse into the Connections screen
// fetch result. Prices, traits, and provider failure codes stay off the screen.

import type { ModelInfo } from './catalog.ts'
import { readCatalog } from './botEditor.ts'
import { DefinitionProblem } from './botDefinition.ts'

export class CatalogRefreshProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'CatalogRefreshProblem'
    }
}

export type CatalogRefresh = {
    succeeded: boolean
    models: ModelInfo[]
}

export function readCatalogRefresh(value: unknown): CatalogRefresh {
    const record = objectOf(value)
    if (typeof record.succeeded !== 'boolean') throw unreadable('succeeded')
    try {
        return { succeeded: record.succeeded, models: readCatalog(record.models) }
    } catch (error) {
        if (error instanceof DefinitionProblem) throw unreadable('models')
        throw error
    }
}

function objectOf(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable('catalog refresh')
    return value as Record<string, unknown>
}

function unreadable(field: string): CatalogRefreshProblem {
    return new CatalogRefreshProblem(`The server’s ${field} could not be read.`)
}
