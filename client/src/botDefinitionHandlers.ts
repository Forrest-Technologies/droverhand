// HTTP handlers for the v1 bot definition. Screens keep calling definition, updateBot, and makeBot.
// Wire them from the shared transport; do not import this module from a screen.
//
// Registration, in client/src/actions.ts (owned outside this module):
// 1. Add botDefinitionActions to implementedActions: 'definition', 'updateBot', 'makeBot'.
// 2. After scope(client, args) in dispatch:
//      if (action === 'definition' || action === 'updateBot' || action === 'makeBot') {
//          return handleBotDefinition(scopedHttp, action, args)
//      }
// createDroverClient does not expose the session. In client/src/api.ts return two more members:
//      spaceId: () => session.spaceId ?? '',
//      request: (method: string, path: string, body?: unknown) => session.request(method, path, body),
// scopedHttp is { spaceId: client.spaceId(), request: client.request }.
// definition returns Crew's flat fields plus saved, baseline, and the nested v1 objects.
// updateBot reads args.bot and args.saved (that saved object). It also reads args.edits or Crew's patch:
// name, description, instructions, approval, connection, model, handle, limits, symbol, portrait,
// and the behavior booleans. It GETs the definition, throws StaleDefinition when an edited field
// changed since saved, and PUTs only changed fields. A sent modelSettings, memorySettings,
// sandboxSettings, or runLimits object includes fallbacks, useSpaceFallbacks, note limits,
// size, cpu, memoryMb, and maxJudgedChecks. Null means the server keeps the stored value.
// Pass args.saved from the definition response. Without it, only previousName, previousHandle,
// previousChoice, and previousSymbol can detect a stale identity edit.
// makeBot reads name, instructions, connection, model, parent, and key. key is the CreateBot
// request id and must be a UUID. POST /api/spaces/{spaceId}/bots, then GET .../bots/{id}/definition.
// CreateBotError.reuseRequestId is true for status 0 and 5xx: send the same key again.
// A 4xx refusal sets requestId to null: the next attempt needs a new key.
// When CreateBotError.botId is set, the bot already exists. PUT its definition and do not POST again.

import { ApiError } from './http.ts'
import {
    type BotDefinition,
    type BotSummary,
    type CreateBotRequest,
    type DefinitionEdits,
    type DefinitionLocks,
    type Draft,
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

export const botDefinitionRegistration = `Add botDefinitionActions to implementedActions in client/src/actions.ts: 'definition', 'updateBot', 'makeBot'.
After scope(client, args) in dispatch, return handleBotDefinition(scopedHttp, action, args) for those three actions.
In client/src/api.ts, return spaceId: () => session.spaceId ?? '' and request: (method, path, body) => session.request(method, path, body).
scopedHttp is { spaceId: client.spaceId(), request: client.request }.
definition returns Crew fields plus saved, baseline, and nested v1 objects.
updateBot requires args.bot and args.saved from that response. It accepts args.edits or Crew's patch (name, description, instructions, approval, connection, model, handle, limits, symbol, portrait, behavior booleans).
It GETs /api/spaces/{spaceId}/bots/{botId}/definition, throws StaleDefinition when an edited field changed, and PUTs only changed fields. Sent nested objects keep fallbacks, useSpaceFallbacks, note limits, sandbox size, and maxJudgedChecks. Null keeps the stored value.
makeBot reads name, instructions, connection, model, parent, and key (a UUID request id). POST /api/spaces/{spaceId}/bots then GET the definition.
CreateBotError.reuseRequestId is true on status 0 and 5xx, and the same key must be sent again. On 4xx, requestId is null and the next attempt needs a new key.
When CreateBotError.botId is set and reuseRequestId is false, PUT that bot's definition and do not POST again.`

export async function loadBotDefinition(http: ScopedHttp, botId: string, locks?: DefinitionLocks): Promise<Draft> {
    const value = await call(http, 'GET', botPath(http, botId, '/definition'))
    return draftFrom(readBotDetail(value), locks)
}

export async function saveBotDefinition(http: ScopedHttp, draft: Draft): Promise<Draft> {
    const problem = validateDefinition(draft.saved, draft.edits, draft.locks)
    if (problem) throw new DefinitionProblem(problem)
    const current = readBotDetail(await call(http, 'GET', botPath(http, draft.saved.id, '/definition')))
    const plan = planSave(draft.saved, current, draft.edits)
    if (!plan.ok) throw new StaleDefinition(plan.fields)
    if (plan.empty) return draftFrom(current, draft.locks)
    const saved = readBotDetail(await call(http, 'PUT', botPath(http, draft.saved.id, '/definition'), plan.body))
    return draftFrom(saved, draft.locks)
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
        const draft = await loadBotDefinition(http, required(args, 'bot'), readLocks(args.locks))
        return toCrewDefinition(draft)
    }
    if (action === 'updateBot') {
        const botId = required(args, 'bot')
        const locks = readLocks(args.locks)
        const edits = editsFromAction(args)
        if (args.saved) {
            const saved = readBotDetail(args.saved)
            if (saved.id !== botId) throw new DefinitionProblem('The draft belongs to another bot.')
            const draft = await saveBotDefinition(http, { saved, baseline: '', edits, locks })
            return toCrewDefinition(draft)
        }
        const current = await loadBotDefinition(http, botId, locks)
        const fields = previousConflict(current.saved, args, edits)
        if (fields.length > 0) throw new StaleDefinition(fields)
        const draft = await saveBotDefinition(http, { ...current, edits })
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
            locks: readLocks(args.locks),
        })
        return made
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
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
