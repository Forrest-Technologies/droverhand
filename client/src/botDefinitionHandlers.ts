import { ApiError } from './http.ts'
import {
    type BotDefinition,
    type BotSummary,
    type CreateBotRequest,
    type DefinitionEdits,
    type DefinitionLocks,
    type Draft,
    type RunLimitCeilings,
    DefinitionProblem,
    StaleDefinition,
    createBotRequest,
    draftFrom,
    editsFromAction,
    planSave,
    readBotDetail,
    readBotSummary,
    readLocks,
    requestIdPolicy,
    toCrewDefinition,
    validateDefinition,
} from './botDefinition.ts'
import { readRunLimitOptions } from './botLimits.ts'
import { loadSpaceLocks } from './botEditorHandlers.ts'
import {
    applyKnownCapabilities,
    modelSaveProblem,
    readCatalogModels,
    type ModelContext,
} from './botModel.ts'

export const botDefinitionActions = ['definition', 'updateBot', 'makeBot'] as const

export type ScopedHttp = {
    spaceId: string
    request(method: string, path: string, body?: unknown): Promise<{ status: number; value: unknown }>
}

export class CreateBotError extends Error {
    readonly status: number
    readonly requestId: string | null
    readonly botId: string | null

    constructor(message: string, status: number, requestId: string | null, botId: string | null) {
        super(message)
        this.name = 'CreateBotError'
        this.status = status
        this.requestId = requestId
        this.botId = botId
    }

    get reuseRequestId(): boolean {
        return this.requestId !== null
    }
}

export async function loadBotDefinition(
    http: ScopedHttp,
    botId: string,
    locks?: DefinitionLocks,
    runCeilings?: RunLimitCeilings,
): Promise<Draft> {
    const value = await call(http, 'GET', botPath(http, botId, '/definition'))
    return draftFrom(readBotDetail(value), locks, runCeilings)
}

export async function loadRunLimitCeilings(http: ScopedHttp, botId: string): Promise<RunLimitCeilings | undefined> {
    try {
        return readRunLimitOptions(await call(http, 'GET', botPath(http, botId, '/limits/options')))
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError || error instanceof DefinitionProblem) return undefined
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return undefined
        throw error
    }
}

export async function saveBotDefinition(http: ScopedHttp, draft: Draft, context?: ModelContext): Promise<Draft> {
    const touched = modelFieldsTouched(draft.edits)
    const edits = context?.catalog && touched ? applyKnownCapabilities(draft.saved, draft.edits, context.catalog) : draft.edits
    const ceilings = draft.runCeilings ?? (edits.runLimits ? await loadRunLimitCeilings(http, draft.saved.id) : undefined)
    const problem =
        validateDefinition(draft.saved, edits, draft.locks, ceilings) ??
        (context && touched ? modelSaveProblem(draft.saved, edits, context) : null)
    if (problem) throw new DefinitionProblem(problem)
    const current = readBotDetail(await call(http, 'GET', botPath(http, draft.saved.id, '/definition')))
    const plan = planSave(draft.saved, current, edits)
    if (!plan.ok) throw new StaleDefinition(plan.fields)
    if (plan.empty) return draftFrom(current, draft.locks, ceilings)
    const saved = readBotDetail(await call(http, 'PUT', botPath(http, draft.saved.id, '/definition'), plan.body))
    return draftFrom(saved, draft.locks, ceilings)
}

export async function createBot(
    http: ScopedHttp,
    input: {
        name?: string | null
        instructions?: string | null
        modelConnectionId: string
        model?: string | null
        parentBotId?: string | null
        requestId?: string | null
        definition?: DefinitionEdits
        locks?: DefinitionLocks
    },
): Promise<{ summary: BotSummary; definition: ReturnType<typeof toCrewDefinition>; requestId: null }> {
    const requestId = input.requestId ?? newRequestId()
    const body: CreateBotRequest = createBotRequest({ ...input, requestId })
    let summary: BotSummary
    try {
        summary = readBotSummary(await call(http, 'POST', collectionPath(http), body))
    } catch (error) {
        throw transportFailure(error, requestId, null)
    }
    let draft: Draft
    try {
        draft = await loadBotDefinition(http, summary.id, input.locks)
    } catch (error) {
        throw transportFailure(error, requestId, summary.id)
    }
    if (input.definition && Object.keys(input.definition).length > 0) {
        try {
            draft = await saveBotDefinition(http, { ...draft, edits: input.definition })
        } catch (error) {
            if (error instanceof DefinitionProblem || error instanceof StaleDefinition) {
                throw new CreateBotError(error.message, 400, null, summary.id)
            }
            throw transportFailure(error, requestId, summary.id)
        }
    }
    return { summary, definition: toCrewDefinition(draft), requestId: null }
}

export async function handleBotDefinition(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'definition') {
        const locks = await editorLocks(http, args)
        const botId = required(args, 'bot')
        const [draft, ceilings] = await Promise.all([
            loadBotDefinition(http, botId, locks),
            args.includeRunCeilings === true ? loadRunLimitCeilings(http, botId) : undefined,
        ])
        draft.runCeilings = ceilings
        return toCrewDefinition(draft)
    }
    if (action === 'updateBot') {
        const botId = required(args, 'bot')
        const locks = await editorLocks(http, args)
        const edits = editsFromAction(args)
        const context = modelContextFrom(args, locks)
        if (args.saved) {
            const saved = readBotDetail(args.saved)
            if (saved.id !== botId) throw new DefinitionProblem('The draft belongs to another bot.')
            const draft = await saveBotDefinition(http, { saved, baseline: '', edits, locks }, context)
            return toCrewDefinition(draft)
        }
        const current = await loadBotDefinition(http, botId, locks)
        const fields = previousConflict(current.saved, args, edits)
        if (fields.length > 0) throw new StaleDefinition(fields)
        const draft = await saveBotDefinition(http, { ...current, edits }, context)
        return toCrewDefinition(draft)
    }
    if (action === 'makeBot') {
        const parent = firstText(args, 'parentBotId', 'parent')
        const requestId = firstText(args, 'requestId', 'key')
        const made = await createBot(http, {
            name: typeof args.name === 'string' ? args.name : '',
            instructions: typeof args.instructions === 'string' ? args.instructions : '',
            modelConnectionId: firstText(args, 'modelConnectionId', 'connection') ?? '',
            model: typeof args.model === 'string' ? args.model : '',
            parentBotId: parent ? parent : null,
            requestId,
            definition: isRecord(args.definition) ? (args.definition as DefinitionEdits) : undefined,
            locks: await editorLocks(http, args),
        })
        return made
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function editorLocks(http: ScopedHttp, args: Record<string, unknown>) {
    return readLocks(args.locks) ?? (await loadSpaceLocks(http))
}

function modelFieldsTouched(edits: Draft['edits']): boolean {
    return (
        edits.model !== undefined ||
        edits.modelConnectionId !== undefined ||
        edits.modelSettings !== undefined ||
        (edits.sandboxSettings != null && 'screenReader' in edits.sandboxSettings)
    )
}

export function modelContextFrom(args: Record<string, unknown>, locks: Draft['locks']): ModelContext | undefined {
    if (!Array.isArray(args.catalog) && args.readers === undefined && args.spaceDefault === undefined) return undefined
    const context: ModelContext = { locks }
    if (Array.isArray(args.catalog)) context.catalog = readCatalogModels(args.catalog)
    if (args.readers === null) context.readers = null
    else if (Array.isArray(args.readers)) context.readers = args.readers as ModelContext['readers']
    if (args.spaceDefault && typeof args.spaceDefault === 'object') {
        context.spaceDefault = args.spaceDefault as ModelContext['spaceDefault']
    }
    return context
}

function previousConflict(current: BotDefinition, args: Record<string, unknown>, edits: DefinitionEdits) {
    const fields: string[] = []
    if (typeof args.previousName === 'string' && args.previousName !== current.name && edits.name !== undefined && edits.name.trim() !== current.name) {
        fields.push('name')
    }
    if (
        typeof args.previousHandle === 'string' &&
        args.previousHandle !== current.handle &&
        edits.handle !== undefined &&
        edits.handle.trim() !== current.handle
    ) {
        fields.push('handle')
    }
    if (typeof args.previousChoice === 'boolean' && args.previousChoice !== current.handleChosen && edits.handle !== undefined) {
        fields.push('handle')
    }
    const symbol = current.avatar.emoji ?? ''
    if (typeof args.previousSymbol === 'string' && args.previousSymbol !== symbol && edits.avatar && 'emoji' in edits.avatar) {
        const next = edits.avatar.emoji == null || edits.avatar.emoji.trim() === '' ? '' : edits.avatar.emoji
        if (next !== symbol) fields.push('avatar')
    }
    return fields
}

function transportFailure(error: unknown, requestId: string, botId: string | null): CreateBotError {
    if (error instanceof ApiError) return refused(error.status, requestId, error.message, botId)
    const message = error instanceof Error ? error.message : 'Couldn’t connect. Try again.'
    return refused(0, requestId, message, botId)
}

function refused(status: number, requestId: string, message: string, botId: string | null) {
    return new CreateBotError(message, status, requestIdPolicy(status) === 'reuse' ? requestId : null, botId)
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

function collectionPath(http: ScopedHttp): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots`
}

function botPath(http: ScopedHttp, botId: string, rest = ''): string {
    return `${collectionPath(http)}/${encodeURIComponent(botId)}${rest}`
}

function required(args: Record<string, unknown>, name: string): string {
    const value = args[name]
    if (typeof value !== 'string' || !value) throw new Error('Choose a bot first.')
    return value
}

function firstText(args: Record<string, unknown>, primary: string, fallback: string): string | undefined {
    if (typeof args[primary] === 'string' && args[primary]) return args[primary]
    if (typeof args[fallback] === 'string' && args[fallback]) return args[fallback]
    return undefined
}

function newRequestId(): string {
    const source = globalThis as { crypto?: { randomUUID?: () => string } }
    if (source.crypto?.randomUUID) return source.crypto.randomUUID()
    return '00000000-0000-4000-8000-000000000000'.replace(/0/g, () => Math.floor(Math.random() * 16).toString(16))
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}
