// Loads catalog, space defaults, and vision readers for the bot model draft, then saves through
// the definition path so stale checks, locks, fallbacks, and unedited fields stay in force.
// These lookups are imported by the editor; they are not registered as transport actions here.

import { ApiError } from './http.ts'
import { readConnections } from './botEditor.ts'
import { loadSpaceLocks } from './botEditorHandlers.ts'
import {
    type DefinitionEdits,
    type Draft,
    DefinitionProblem,
    draftFrom,
    previewDefinition,
    readLocks,
} from './botDefinition.ts'
import { loadBotDefinition, saveBotDefinition, type ScopedHttp } from './botDefinitionHandlers.ts'
import {
    type CatalogModel,
    type ModelContext,
    type ModelEdit,
    type ModelProjection,
    type ScreenReaderChoice,
    type SpaceModelChoices,
    type SpaceModelDefault,
    applyKnownCapabilities,
    applyModelChoice,
    mergeModelEdits,
    modelEditsFrom,
    modelSaveProblem,
    projectModel,
    readCatalogModels,
    readerChoices,
    readSpaceModelDefault,
    readSpaceModels,
} from './botModel.ts'

export type BotModelView = {
    draft: Draft
    projection: ModelProjection
    catalog: CatalogModel[]
    connections: ReturnType<typeof readConnections>
    readers: ScreenReaderChoice[] | null
    spaceDefault?: SpaceModelDefault
    spaceModels?: SpaceModelChoices
}

export async function loadBotModel(http: ScopedHttp, botId: string, locks?: Draft['locks']): Promise<BotModelView> {
    const resolved = locks ?? readLocks(undefined) ?? (await loadSpaceLocks(http))
    const draft = await loadBotDefinition(http, botId, resolved)
    const defaults = await loadDefaults(http)
    const connections = readConnections(await call(http, 'GET', spacePath(http, '/model-connections')))
    const catalog = await loadCatalog(http, draft.saved.modelConnectionId)
    const readers = await loadReaders(http, connections, draft.saved.modelConnectionId, catalog)
    const spaceModels = await loadSpaceModels(http)
    const spaceDefault = defaults
    const context: ModelContext = {
        catalog,
        connections,
        readers,
        spaceDefault,
        locks: draft.locks,
    }
    return {
        draft,
        projection: projectModel(previewDefinition(draft.saved, draft.edits), context),
        catalog,
        connections,
        readers,
        spaceDefault,
        spaceModels,
    }
}

export async function saveBotModel(
    http: ScopedHttp,
    draft: Draft,
    edit: ModelEdit | DefinitionEdits,
    context: ModelContext = {},
): Promise<BotModelView> {
    const loaded = context.catalog ? context : await reloadContext(http, draft, context)
    const incoming = isModelEdit(edit) ? modelEditsFrom(edit, loaded.spaceDefault) : edit
    let edits = mergeModelEdits(draft.edits, incoming)
    if (
        incoming.modelConnectionId !== undefined ||
        incoming.model !== undefined ||
        (isModelEdit(edit) && edit.useSpaceDefault)
    ) {
        const connectionId = previewDefinition(draft.saved, edits).modelConnectionId
        const catalog =
            loaded.catalog && connectionId === draft.saved.modelConnectionId
                ? loaded.catalog
                : await loadCatalog(http, connectionId)
        const connection = loaded.connections?.find((item) => item.id === connectionId)
        edits = applyModelChoice(draft.saved, edits, {
            modelConnectionId: incoming.modelConnectionId,
            model: incoming.model,
            catalog,
            defaultModel: connection?.defaultModel,
        })
        loaded.catalog = catalog
    } else {
        edits = applyKnownCapabilities(draft.saved, edits, loaded.catalog)
    }
    const problem = modelSaveProblem(draft.saved, edits, loaded)
    if (problem) throw new DefinitionProblem(problem)
    const saved = await saveBotDefinition(http, { ...draft, edits, locks: draft.locks ?? loaded.locks }, loaded)
    const catalog = loaded.catalog ?? (await loadCatalog(http, saved.saved.modelConnectionId))
    const connections = loaded.connections ?? readConnections(await call(http, 'GET', spacePath(http, '/model-connections')))
    const readers =
        loaded.readers === undefined
            ? await loadReaders(http, connections, saved.saved.modelConnectionId, catalog)
            : loaded.readers
    const next: ModelContext = { ...loaded, catalog, connections, readers, locks: saved.locks }
    return {
        draft: saved,
        projection: projectModel(saved.saved, next),
        catalog,
        connections,
        readers,
        spaceDefault: loaded.spaceDefault,
        spaceModels: undefined,
    }
}

export function projectDraft(draft: Draft, context: ModelContext = {}): ModelProjection {
    return projectModel(previewDefinition(draft.saved, draft.edits), { ...context, locks: context.locks ?? draft.locks })
}

async function reloadContext(http: ScopedHttp, draft: Draft, context: ModelContext): Promise<ModelContext> {
    const connections = context.connections ?? readConnections(await call(http, 'GET', spacePath(http, '/model-connections')))
    const catalog = context.catalog ?? (await loadCatalog(http, previewDefinition(draft.saved, draft.edits).modelConnectionId))
    const readers =
        context.readers === undefined
            ? await loadReaders(http, connections, draft.saved.modelConnectionId, catalog)
            : context.readers
    const spaceDefault = context.spaceDefault ?? (await loadDefaults(http))
    const locks = context.locks ?? draft.locks ?? (await loadSpaceLocks(http))
    return { connections, catalog, readers, spaceDefault, locks }
}

async function loadCatalog(http: ScopedHttp, connectionId: string): Promise<CatalogModel[]> {
    return readCatalogModels(
        await call(http, 'GET', spacePath(http, `/model-connections/${encodeURIComponent(connectionId)}/models`)),
    )
}

async function loadReaders(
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

async function loadDefaults(http: ScopedHttp): Promise<SpaceModelDefault | undefined> {
    try {
        return readSpaceModelDefault(await call(http, 'GET', spacePath(http, '/bot-defaults')))
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError) return undefined
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return undefined
        throw error
    }
}

async function loadSpaceModels(http: ScopedHttp): Promise<SpaceModelChoices | undefined> {
    try {
        return readSpaceModels(await call(http, 'GET', spacePath(http, '/models')))
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError || error instanceof DefinitionProblem) return undefined
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return undefined
        throw error
    }
}

function isModelEdit(edit: ModelEdit | DefinitionEdits): edit is ModelEdit {
    return (
        'temperature' in edit ||
        'maxOutputTokens' in edit ||
        'reasoningEffort' in edit ||
        'webSearch' in edit ||
        'structuredOutput' in edit ||
        'screenReader' in edit ||
        'useSpaceDefault' in edit
    )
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
