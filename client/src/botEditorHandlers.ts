import { DefinitionProblem } from './botDefinition.ts'
import {
    type CatalogModel, type ScreenReaderChoice, type SpaceModelDefault,
    readCatalogModels, readerChoices, readSpaceModelDefault,
} from './botModel.ts'
import { readModelCatalogEntry } from './catalogSettings.ts'
import { ApiError } from './http.ts'
import type { DefinitionLocks } from './botDefinition.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    connectionIdOf,
    locksFromDefaults,
    readApprovals,
    readCatalog,
    readConnections,
} from './botEditor.ts'
import { newUuid } from './uuid.ts'

export const botEditorActions = ['connections', 'approvals', 'catalog', 'newBot', 'modelOptions'] as const

export async function loadSpaceLocks(http: ScopedHttp): Promise<DefinitionLocks | undefined> {
    try {
        return locksFromDefaults(await call(http, 'GET', spacePath(http, '/bot-defaults')))
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError) return undefined
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return undefined
        throw error
    }
}

export async function handleBotEditor(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    // The server works out the bot's id from this, so a retry with the same value returns the same bot.
    if (action === 'newBot') return newUuid()
    if (action === 'connections') return readConnections(await call(http, 'GET', spacePath(http, '/model-connections')))
    if (action === 'approvals') return readApprovals(await call(http, 'GET', spacePath(http, '/approvals')))
    if (action === 'modelOptions') return loadModelOptions(http, connectionIdOf(args))
    if (action === 'catalog') {
        const connection = connectionIdOf(args)
        const rows = await call(http, 'GET', spacePath(http, `/model-connections/${encodeURIComponent(connection)}/models`))
        if (typeof args.detail === 'string') {
            if (!Array.isArray(rows)) throw new DefinitionProblem('The model catalog could not be read.')
            const item = rows.find(row => row?.model === args.detail)
            if (!item) throw new ApiError(404, 'This model is no longer listed. Go back and reload the catalog.')
            return readModelCatalogEntry(item)
        }
        return readCatalog(rows)
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

export async function loadModelOptions(http: ScopedHttp, connectionId: string) {
    const [catalog, spaceDefault, connections] = await Promise.all([
        loadCatalog(http, connectionId),
        loadDefaults(http),
        call(http, 'GET', spacePath(http, '/model-connections')).then(readConnections),
    ])
    const readers = await loadReaders(http, connections, connectionId, catalog)
    return { catalog, spaceDefault, readers }
}

export async function loadCatalog(http: ScopedHttp, connectionId: string): Promise<CatalogModel[]> {
    return readCatalogModels(
        await call(http, 'GET', spacePath(http, `/model-connections/${encodeURIComponent(connectionId)}/models`)),
    )
}

export async function loadReaders(
    http: ScopedHttp,
    connections: ReturnType<typeof readConnections>,
    currentId: string,
    currentCatalog: CatalogModel[],
): Promise<ScreenReaderChoice[] | null> {
    try {
        const catalogs: Record<string, CatalogModel[]> = { [currentId]: currentCatalog }
        for (const connection of connections) {
            if (catalogs[connection.id]) continue
            catalogs[connection.id] = await loadCatalog(http, connection.id)
        }
        return readerChoices(connections, catalogs)
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError || error instanceof DefinitionProblem) return null
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return null
        throw error
    }
}

export async function loadDefaults(http: ScopedHttp): Promise<SpaceModelDefault | undefined> {
    try {
        return readSpaceModelDefault(await call(http, 'GET', spacePath(http, '/bot-defaults')))
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError) return undefined
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return undefined
        throw error
    }
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
