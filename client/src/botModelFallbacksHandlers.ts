// Loads bot or space fallback drafts and the effective model chain, then saves through the
// definition path or PUT /model-fallbacks so stale checks, tenant scope, and unrelated fields stay.

import { ApiError } from './http.ts'
import { readConnections } from './botEditor.ts'
import { loadSpaceLocks } from './botEditorHandlers.ts'
import {
    type DefinitionEdits,
    type Draft,
    type ModelFallback,
    DefinitionProblem,
    previewDefinition,
    readBotDetail,
    toCrewDefinition,
} from './botDefinition.ts'
import { loadBotDefinition, saveBotDefinition, type ScopedHttp } from './botDefinitionHandlers.ts'
import { type SpaceModelChoices, readSpaceModels } from './botModel.ts'
import {
    type BotFallbackEdit,
    type BotFallbackProjection,
    type BotModelChain,
    type FallbackContext,
    type SpaceFallbackEdit,
    type SpaceFallbackProjection,
    StaleFallbacks,
    applyBotFallbackEdit,
    applySpaceFallbackEdit,
    botFallbackSaveProblem,
    copyFallbacks,
    fallbacksFromAction,
    mergeFallbackEdits,
    projectBotFallbacks,
    projectSpaceFallbacks,
    readBotModelChain,
    readSpaceFallbacks,
    sameFallbacks,
    spaceFallbackSaveProblem,
    spaceFallbacksFromAction,
} from './botModelFallbacks.ts'

export const botModelFallbackActions = [
    'botFallbacks',
    'saveBotFallbacks',
    'spaceFallbacks',
    'saveSpaceFallbacks',
    'botModelChain',
] as const

export type BotFallbackView = {
    scope: 'bot'
    draft: Draft
    projection: BotFallbackProjection
    definition: ReturnType<typeof toCrewDefinition>
    spaceFallbacks: ModelFallback[]
    chain: BotModelChain
    connections: ReturnType<typeof readConnections>
    spaceModels?: SpaceModelChoices
}

export type SpaceFallbackView = {
    scope: 'space'
    saved: ModelFallback[]
    fallbacks: ModelFallback[]
    projection: SpaceFallbackProjection
    connections: ReturnType<typeof readConnections>
    spaceModels?: SpaceModelChoices
}

export { StaleFallbacks }

export async function loadBotFallbacks(http: ScopedHttp, botId: string, locks?: Draft['locks']): Promise<BotFallbackView> {
    const resolved = locks ?? (await loadSpaceLocks(http))
    const draft = await loadBotDefinition(http, botId, resolved)
    const context = await loadFallbackContext(http, botId)
    return botViewOf(draft, context)
}

export async function loadSpaceFallbackList(http: ScopedHttp): Promise<SpaceFallbackView> {
    const saved = readSpaceFallbacks(await call(http, 'GET', spacePath(http, '/model-fallbacks'))).fallbacks
    const context = await loadPickerContext(http)
    return spaceViewOf(saved, saved, context)
}

export async function loadBotModelChain(http: ScopedHttp, botId: string): Promise<BotModelChain> {
    return readBotModelChain(await call(http, 'GET', botPath(http, botId, '/model-chain')))
}

export async function saveBotFallbacks(
    http: ScopedHttp,
    draft: Draft,
    edit: BotFallbackEdit | DefinitionEdits,
    context: FallbackContext = {},
): Promise<BotFallbackView> {
    const spaceFallbacks = context.spaceFallbacks ?? (await loadSpaceFallbacks(http))
    const incoming = isDefinitionEdits(edit)
        ? edit
        : applyBotFallbackEdit(draft.saved, draft.edits, edit, spaceFallbacks)
    const edits = mergeFallbackEdits(draft.edits, incoming)
    const loaded = { ...context, spaceFallbacks }
    const problem = botFallbackSaveProblem(draft.saved, edits, loaded)
    if (problem) {
        throw new DefinitionProblem(problem)
    }
    const saved = await saveBotDefinition(http, { ...draft, edits, locks: draft.locks })
    const chain = await loadBotModelChain(http, saved.saved.id)
    return botViewOf(saved, { ...loaded, chain, spaceFallbacks: await loadSpaceFallbacks(http) })
}

export async function saveSpaceFallbacks(
    http: ScopedHttp,
    saved: ModelFallback[],
    edit: SpaceFallbackEdit | ModelFallback[],
    context: FallbackContext = {},
): Promise<SpaceFallbackView> {
    const next = Array.isArray(edit) ? copyFallbacks(edit) : applySpaceFallbackEdit(saved, edit)
    const problem = spaceFallbackSaveProblem(next, context)
    if (problem) {
        throw new DefinitionProblem(problem)
    }
    const current = readSpaceFallbacks(await call(http, 'GET', spacePath(http, '/model-fallbacks'))).fallbacks
    if (!sameFallbacks(current, saved) && !sameFallbacks(current, next)) {
        throw new StaleFallbacks('space')
    }
    if (sameFallbacks(current, next)) {
        return spaceViewOf(current, current, { ...context, ...(await loadPickerContext(http)) })
    }
    const written = readSpaceFallbacks(
        await call(http, 'PUT', spacePath(http, '/model-fallbacks'), { fallbacks: next }),
    ).fallbacks
    return spaceViewOf(written, written, { ...context, ...(await loadPickerContext(http)) })
}

export function projectFallbackDraft(draft: Draft, context: FallbackContext = {}): BotFallbackProjection {
    return projectBotFallbacks(previewDefinition(draft.saved, draft.edits), context, draft.saved)
}

export async function handleBotModelFallbacks(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'botFallbacks') {
        return loadBotFallbacks(http, requiredBot(args), args.locks as Draft['locks'] | undefined)
    }
    if (action === 'botModelChain') {
        return loadBotModelChain(http, requiredBot(args))
    }
    if (action === 'spaceFallbacks') {
        return loadSpaceFallbackList(http)
    }
    if (action === 'saveBotFallbacks') {
        const botId = requiredBot(args)
        const incoming = isRecord(args.edits) && isDefinitionEdits(args.edits as DefinitionEdits)
            ? (args.edits as DefinitionEdits)
            : fallbacksFromAction(args)
        if (args.saved) {
            const saved = readBotDetail(args.saved)
            if (saved.id !== botId) {
                throw new DefinitionProblem('The draft belongs to another bot.')
            }
            const spaceFallbacks = Array.isArray(args.spaceFallbacks)
                ? args.spaceFallbacks.map((item) => item as ModelFallback)
                : undefined
            return saveBotFallbacks(http, { saved, baseline: '', edits: {}, locks: args.locks as Draft['locks'] }, incoming, {
                spaceFallbacks,
            })
        }
        const current = await loadBotFallbacks(http, botId)
        return saveBotFallbacks(http, current.draft, incoming, current)
    }
    if (action === 'saveSpaceFallbacks') {
        const incoming = spaceFallbacksFromAction(args)
        const loaded = Array.isArray(args.saved)
            ? args.saved.map((item) => item as ModelFallback)
            : (await loadSpaceFallbackList(http)).saved
        return saveSpaceFallbacks(http, loaded, incoming)
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function loadFallbackContext(http: ScopedHttp, botId: string): Promise<FallbackContext> {
    const spaceFallbacks = await loadSpaceFallbacks(http)
    const chain = await loadBotModelChain(http, botId)
    const picker = await loadPickerContext(http)
    return { spaceFallbacks, chain, ...picker }
}

async function loadPickerContext(http: ScopedHttp): Promise<Pick<FallbackContext, 'connections' | 'spaceModels'>> {
    const connections = await failOpen(async () => readConnections(await call(http, 'GET', spacePath(http, '/model-connections'))))
    const spaceModels = await failOpen(async () => readSpaceModels(await call(http, 'GET', spacePath(http, '/models'))))
    return { connections: connections ?? undefined, spaceModels }
}

async function loadSpaceFallbacks(http: ScopedHttp): Promise<ModelFallback[]> {
    return readSpaceFallbacks(await call(http, 'GET', spacePath(http, '/model-fallbacks'))).fallbacks
}

function botViewOf(draft: Draft, context: FallbackContext): BotFallbackView {
    const chain = context.chain ?? { models: [] }
    return {
        scope: 'bot',
        draft,
        projection: projectFallbackDraft(draft, context),
        definition: toCrewDefinition(draft),
        spaceFallbacks: copyFallbacks(context.spaceFallbacks ?? []),
        chain,
        connections: context.connections ?? [],
        spaceModels: context.spaceModels ?? undefined,
    }
}

function spaceViewOf(
    saved: ModelFallback[],
    fallbacks: ModelFallback[],
    context: FallbackContext,
): SpaceFallbackView {
    return {
        scope: 'space',
        saved: copyFallbacks(saved),
        fallbacks: copyFallbacks(fallbacks),
        projection: projectSpaceFallbacks(fallbacks, context, saved),
        connections: context.connections ?? [],
        spaceModels: context.spaceModels ?? undefined,
    }
}

function isDefinitionEdits(edit: BotFallbackEdit | DefinitionEdits): edit is DefinitionEdits {
    return 'modelSettings' in edit || 'model' in edit || 'modelConnectionId' in edit || 'name' in edit
}

async function failOpen<T>(read: () => Promise<T>): Promise<T | undefined> {
    try {
        return await read()
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError || error instanceof DefinitionProblem) {
            return undefined
        }
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') {
            return undefined
        }
        throw error
    }
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) {
        throw new Error('Choose a space first.')
    }
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, problemTitle(result.value, result.status))
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) {
            throw new ApiError(0, error.message)
        }
        throw error
    }
}

function problemTitle(value: unknown, status: number): string {
    if (value && typeof value === 'object' && 'title' in value && typeof value.title === 'string' && value.title) {
        return value.title
    }
    return `The server refused the request (${status}).`
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}

function botPath(http: ScopedHttp, botId: string, rest = ''): string {
    return `${spacePath(http, '/bots')}/${encodeURIComponent(botId)}${rest}`
}

function requiredBot(args: Record<string, unknown>): string {
    const value = args.bot
    if (typeof value !== 'string' || !value) {
        throw new Error('Choose a bot first.')
    }
    return value
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}
