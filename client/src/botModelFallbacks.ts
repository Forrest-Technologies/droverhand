// Contract v1 model fallbacks: typed bot and space drafts, ordered add/remove/reorder, the space
// inheritance toggle, and the effective chain. Screens bind to the projection. Bot saves go through
// the definition draft so unrelated model settings stay stored. Space saves replace the space list
// on PUT /model-fallbacks. The chain is a read of GET .../model-chain.
//
// Binding contract for UX
// - scope is 'bot' or 'space'. Never mix the two drafts.
// - Bot projection.rows is the list a person edits. When inheritsSpace is true, those rows are the
//   space list and list edits first copy that list onto the bot, then turn inheritance off.
// - inherit.value is useSpaceFallbacks. inherit.shown is true only on a bot. Turning it on clears
//   the bot list so the space list takes effect. Turning it off copies the space list onto the bot.
// - source is 'bot', 'space', or 'none' after ResolveFallbacks: a non-empty bot list wins; an empty
//   bot list uses the space list only when useSpaceFallbacks is true.
// - chain.models is the server's effective chain (primary first). It can omit a stored fallback
//   whose connection or catalog entry is gone. Stored rows still show that fallback.
// - maxFallbacks is 5. add is refused at the limit. reorder uses from/to indexes.
// - Bot save writes modelSettings.fallbacks and useSpaceFallbacks with the rest of modelSettings.
// - Space save writes { fallbacks }. Members can read; owners and admins write. The server returns 403.

import type { Connection } from './client.ts'
import {
    type BotDefinition,
    type DefinitionEdits,
    type ModelFallback,
    type ModelSettings,
    DefinitionProblem,
    modelLimit,
    previewDefinition,
} from './botDefinition.ts'
import { type SpaceModel, type SpaceModelChoices } from './botModel.ts'

export const maxFallbacks = 5
export const inheritLabel = 'Use the space fallback list'
export const ownListLabel = "This bot's own fallback list"
export const spaceListLabel = 'Space fallback list'
export const memberSpaceNote = 'Owners and admins change the space fallback list. You can read it.'
export const emptyChainNotice = 'This bot has no fallback models after its primary model.'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export type FallbackScope = 'bot' | 'space'
export type FallbackSource = 'bot' | 'space' | 'none'

export type FallbackRow = {
    index: number
    connectionId: string
    model: string
    key: string
    label: string
    connectionName: string | null
    canMoveUp: boolean
    canMoveDown: boolean
    canRemove: boolean
}

export type ChainCapabilities = {
    tools: boolean
    vision: boolean
    contextTokens: number | null
    structuredOutput: boolean
}

export type ChainPrices = {
    input: number | null
    output: number | null
    currency: string
}

export type ModelChainEntry = {
    connectionId: string
    connectionName: string
    connectionStatus: string
    model: string
    displayName: string
    capabilities: ChainCapabilities
    prices: ChainPrices
    privacyMode: string | null
    mismatches: string[]
}

export type BotModelChain = {
    models: ModelChainEntry[]
}

export type SpaceModelFallbacks = {
    fallbacks: ModelFallback[]
}

export type FallbackChoice = {
    connectionId: string
    model: string
    label: string
    connectionName: string | null
    value: string
}

export type FallbackContext = {
    spaceFallbacks?: ModelFallback[]
    connections?: Connection[]
    spaceModels?: SpaceModelChoices | null
    chain?: BotModelChain | null
}

export type BotFallbackEdit = {
    fallbacks?: ModelFallback[] | null
    useSpaceFallbacks?: boolean
    inheritSpace?: boolean
    add?: ModelFallback | string
    remove?: number
    move?: { from: number; to: number }
}

export type SpaceFallbackEdit = {
    fallbacks?: ModelFallback[] | null
    add?: ModelFallback | string
    remove?: number
    move?: { from: number; to: number }
}

export type BotFallbackProjection = {
    scope: 'bot'
    botId: string
    primary: ModelFallback
    storedFallbacks: ModelFallback[]
    useSpaceFallbacks: boolean
    inheritsSpace: boolean
    source: FallbackSource
    rows: FallbackRow[]
    listEditable: boolean
    inherit: { value: boolean; shown: true; label: string }
    spaceFallbacks: ModelFallback[]
    effectiveFallbacks: ModelFallback[]
    chain: BotModelChain | null
    chainNotice: string | null
    choices: FallbackChoice[]
    maxFallbacks: number
    canAdd: boolean
    dirty: boolean
    problem: string | null
}

export type SpaceFallbackProjection = {
    scope: 'space'
    rows: FallbackRow[]
    fallbacks: ModelFallback[]
    choices: FallbackChoice[]
    maxFallbacks: number
    canAdd: boolean
    dirty: boolean
    problem: string | null
    memberNote: string
}

export class StaleFallbacks extends Error {
    readonly scope: FallbackScope

    constructor(scope: FallbackScope) {
        super(
            scope === 'space'
                ? 'The space fallback list changed somewhere else. Reload it before saving.'
                : 'This bot changed somewhere else. Reload it before saving.',
        )
        this.name = 'StaleFallbacks'
        this.scope = scope
    }
}

export function fallbackKey(connectionId: string, model: string): string {
    return `${connectionId}/${model}`
}

export function readFallbackValue(value: string): ModelFallback | null {
    const cut = value.indexOf('/')
    if (cut <= 0) {
        return null
    }
    const connectionId = value.slice(0, cut)
    const model = value.slice(cut + 1).trim()
    if (!uuidPattern.test(connectionId) || connectionId === emptyId || !model) {
        return null
    }
    return { connectionId, model }
}

export function copyFallbacks(fallbacks: ModelFallback[]): ModelFallback[] {
    return fallbacks.map((item) => ({ connectionId: item.connectionId, model: item.model }))
}

export function sameFallbacks(left: ModelFallback[], right: ModelFallback[]): boolean {
    if (left.length !== right.length) {
        return false
    }
    return left.every((item, index) => item.connectionId === right[index]?.connectionId && item.model === right[index]?.model)
}

export function readSpaceFallbacks(value: unknown): SpaceModelFallbacks {
    const record = objectOf(value, 'space fallbacks')
    if (!Array.isArray(record.fallbacks)) {
        throw unreadable('space fallbacks')
    }
    return { fallbacks: record.fallbacks.map(readFallback) }
}

export function readBotModelChain(value: unknown): BotModelChain {
    const record = objectOf(value, 'model chain')
    if (!Array.isArray(record.models)) {
        throw unreadable('model chain')
    }
    return { models: record.models.map(readChainEntry) }
}

export function resolveFallbacks(
    settings: Pick<ModelSettings, 'fallbacks' | 'useSpaceFallbacks'>,
    spaceFallbacks: ModelFallback[] = [],
): ModelFallback[] {
    if (settings.fallbacks.length > 0) {
        return copyFallbacks(settings.fallbacks)
    }
    if (settings.useSpaceFallbacks) {
        return copyFallbacks(spaceFallbacks)
    }
    return []
}

export function fallbackSource(
    settings: Pick<ModelSettings, 'fallbacks' | 'useSpaceFallbacks'>,
    spaceFallbacks: ModelFallback[] = [],
): FallbackSource {
    if (settings.fallbacks.length > 0) {
        return 'bot'
    }
    if (settings.useSpaceFallbacks) {
        return 'space'
    }
    return 'none'
}

export function listProblem(fallbacks: ModelFallback[], primary: ModelFallback | null): string | null {
    if (fallbacks.length > maxFallbacks) {
        return `Choose at most ${maxFallbacks} fallback models.`
    }
    const seen = new Set<string>()
    for (const fallback of fallbacks) {
        const model = fallback.model.trim()
        if (!model || model.length > modelLimit) {
            return 'Choose a model for every fallback.'
        }
        if (!uuidPattern.test(fallback.connectionId) || fallback.connectionId === emptyId) {
            return 'Choose fallback connections from this space.'
        }
        const key = fallbackKey(fallback.connectionId, model)
        if (primary && fallback.connectionId === primary.connectionId && model === primary.model.trim()) {
            return 'A fallback model cannot repeat the primary model.'
        }
        if (seen.has(key)) {
            return 'A fallback model can appear only once.'
        }
        seen.add(key)
    }
    return null
}

export function catalogProblem(
    fallbacks: ModelFallback[],
    context: FallbackContext = {},
): string | null {
    const connections = context.connections
    const models = context.spaceModels?.models
    for (const fallback of fallbacks) {
        const model = fallback.model.trim()
        if (connections && !connections.some((connection) => connection.id === fallback.connectionId)) {
            return 'Choose fallback connections from this space.'
        }
        if (!models) {
            continue
        }
        const listed = models.find((entry) => entry.connectionId === fallback.connectionId && entry.model === model)
        if (!listed) {
            return `The model ${model} is not in that connection's catalog.`
        }
    }
    return null
}

export function fallbackChoices(
    spaceModels: SpaceModel[] | null | undefined,
    connections: Connection[] | undefined,
    primary?: ModelFallback | null,
): FallbackChoice[] {
    const names = new Map((connections ?? []).map((connection) => [connection.id, connection.name]))
    const found: FallbackChoice[] = []
    for (const entry of spaceModels ?? []) {
        if (!entry.connectionId) {
            continue
        }
        if (primary && entry.connectionId === primary.connectionId && entry.model === primary.model) {
            continue
        }
        found.push({
            connectionId: entry.connectionId,
            model: entry.model,
            label: entry.name || entry.model,
            connectionName: names.get(entry.connectionId) ?? entry.kindName,
            value: fallbackKey(entry.connectionId, entry.model),
        })
    }
    return found.sort((left, right) => left.label.localeCompare(right.label, undefined, { sensitivity: 'base' }))
}

export function addFallback(fallbacks: ModelFallback[], next: ModelFallback): ModelFallback[] {
    return [...copyFallbacks(fallbacks), { connectionId: next.connectionId, model: next.model.trim() }]
}

export function removeFallback(fallbacks: ModelFallback[], index: number): ModelFallback[] {
    if (!Number.isInteger(index) || index < 0 || index >= fallbacks.length) {
        throw new DefinitionProblem('Choose a fallback to remove.')
    }
    return fallbacks.filter((_, item) => item !== index).map((item) => ({ ...item }))
}

export function moveFallback(fallbacks: ModelFallback[], from: number, to: number): ModelFallback[] {
    if (!Number.isInteger(from) || !Number.isInteger(to) || from < 0 || to < 0 || from >= fallbacks.length || to >= fallbacks.length) {
        throw new DefinitionProblem('Choose a fallback to move.')
    }
    const next = copyFallbacks(fallbacks)
    const [item] = next.splice(from, 1)
    next.splice(to, 0, item)
    return next
}

export function applyBotFallbackEdit(
    saved: BotDefinition,
    edits: DefinitionEdits,
    edit: BotFallbackEdit,
    spaceFallbacks: ModelFallback[] = [],
): DefinitionEdits {
    const preview = previewDefinition(saved, edits)
    let fallbacks = copyFallbacks(preview.modelSettings.fallbacks)
    let useSpaceFallbacks = preview.modelSettings.useSpaceFallbacks
    const inheriting = fallbacks.length === 0 && useSpaceFallbacks
    if (edit.inheritSpace === true || edit.useSpaceFallbacks === true) {
        fallbacks = []
        useSpaceFallbacks = true
    } else if (edit.inheritSpace === false || edit.useSpaceFallbacks === false) {
        if (inheriting) {
            fallbacks = copyFallbacks(spaceFallbacks)
        }
        useSpaceFallbacks = false
    }
    if (edit.fallbacks !== undefined) {
        fallbacks = (edit.fallbacks ?? []).map((item) => ({ connectionId: item.connectionId, model: item.model.trim() }))
        if (fallbacks.length > 0) {
            useSpaceFallbacks = edit.useSpaceFallbacks ?? false
        }
    }
    const mutating = edit.add !== undefined || edit.remove !== undefined || edit.move !== undefined
    if (mutating && fallbacks.length === 0 && useSpaceFallbacks) {
        fallbacks = copyFallbacks(spaceFallbacks)
        useSpaceFallbacks = false
    }
    if (edit.add !== undefined) {
        fallbacks = addFallback(fallbacks, readEditFallback(edit.add))
        useSpaceFallbacks = false
    }
    if (edit.remove !== undefined) {
        fallbacks = removeFallback(fallbacks, edit.remove)
        useSpaceFallbacks = false
    }
    if (edit.move !== undefined) {
        fallbacks = moveFallback(fallbacks, edit.move.from, edit.move.to)
        useSpaceFallbacks = false
    }
    return mergeFallbackEdits(edits, {
        modelSettings: {
            fallbacks,
            useSpaceFallbacks,
        },
    })
}

export function applySpaceFallbackEdit(fallbacks: ModelFallback[], edit: SpaceFallbackEdit): ModelFallback[] {
    let next = copyFallbacks(fallbacks)
    if (edit.fallbacks !== undefined) {
        next = (edit.fallbacks ?? []).map((item) => ({ connectionId: item.connectionId, model: item.model.trim() }))
    }
    if (edit.add !== undefined) {
        next = addFallback(next, readEditFallback(edit.add))
    }
    if (edit.remove !== undefined) {
        next = removeFallback(next, edit.remove)
    }
    if (edit.move !== undefined) {
        next = moveFallback(next, edit.move.from, edit.move.to)
    }
    return next
}

export function botFallbackEditsFrom(edit: BotFallbackEdit, saved: BotDefinition, spaceFallbacks: ModelFallback[] = []): DefinitionEdits {
    return applyBotFallbackEdit(saved, {}, edit, spaceFallbacks)
}

export function mergeFallbackEdits(saved: DefinitionEdits, extra: DefinitionEdits): DefinitionEdits {
    return {
        ...saved,
        ...extra,
        modelSettings: extra.modelSettings ? { ...saved.modelSettings, ...extra.modelSettings } : saved.modelSettings,
    }
}

export function botFallbackSaveProblem(
    saved: BotDefinition,
    edits: DefinitionEdits,
    context: FallbackContext = {},
): string | null {
    let preview: BotDefinition
    try {
        preview = previewDefinition(saved, edits)
    } catch (error) {
        if (error instanceof DefinitionProblem) {
            return error.message
        }
        throw error
    }
    return (
        listProblem(preview.modelSettings.fallbacks, {
            connectionId: preview.modelConnectionId,
            model: preview.model,
        }) ?? catalogProblem(preview.modelSettings.fallbacks, context)
    )
}

export function spaceFallbackSaveProblem(fallbacks: ModelFallback[], context: FallbackContext = {}): string | null {
    return listProblem(fallbacks, null) ?? catalogProblem(fallbacks, context)
}

export function projectBotFallbacks(
    bot: BotDefinition,
    context: FallbackContext = {},
    saved?: BotDefinition,
): BotFallbackProjection {
    const spaceFallbacks = copyFallbacks(context.spaceFallbacks ?? [])
    const stored = copyFallbacks(bot.modelSettings.fallbacks)
    const inheritsSpace = stored.length === 0 && bot.modelSettings.useSpaceFallbacks
    const source = fallbackSource(bot.modelSettings, spaceFallbacks)
    const shown = inheritsSpace ? spaceFallbacks : stored
    const primary = { connectionId: bot.modelConnectionId, model: bot.model }
    const dirty =
        saved != null &&
        (!sameFallbacks(saved.modelSettings.fallbacks, stored) || saved.modelSettings.useSpaceFallbacks !== bot.modelSettings.useSpaceFallbacks)
    return {
        scope: 'bot',
        botId: bot.id,
        primary,
        storedFallbacks: stored,
        useSpaceFallbacks: bot.modelSettings.useSpaceFallbacks,
        inheritsSpace,
        source,
        rows: rowsOf(shown, context, inheritsSpace),
        listEditable: !inheritsSpace,
        inherit: { value: bot.modelSettings.useSpaceFallbacks, shown: true, label: inheritLabel },
        spaceFallbacks,
        effectiveFallbacks: resolveFallbacks(bot.modelSettings, spaceFallbacks),
        chain: context.chain ?? null,
        chainNotice: context.chain && context.chain.models.length <= 1 ? emptyChainNotice : null,
        choices: fallbackChoices(context.spaceModels?.models, context.connections, primary),
        maxFallbacks,
        canAdd: !inheritsSpace && stored.length < maxFallbacks,
        dirty,
        problem: listProblem(stored, primary) ?? catalogProblem(stored, context),
    }
}

export function projectSpaceFallbacks(
    fallbacks: ModelFallback[],
    context: FallbackContext = {},
    saved?: ModelFallback[],
): SpaceFallbackProjection {
    const current = copyFallbacks(fallbacks)
    return {
        scope: 'space',
        rows: rowsOf(current, context, false),
        fallbacks: current,
        choices: fallbackChoices(context.spaceModels?.models, context.connections),
        maxFallbacks,
        canAdd: current.length < maxFallbacks,
        dirty: saved != null && !sameFallbacks(saved, current),
        problem: spaceFallbackSaveProblem(current, context),
        memberNote: memberSpaceNote,
    }
}

export function fallbacksFromAction(args: Record<string, unknown>): BotFallbackEdit {
    const edit: BotFallbackEdit = {}
    if (Array.isArray(args.fallbacks) || args.fallbacks === null) {
        edit.fallbacks = args.fallbacks === null ? [] : args.fallbacks.map(readFallback)
    }
    if (typeof args.useSpaceFallbacks === 'boolean') {
        edit.useSpaceFallbacks = args.useSpaceFallbacks
    }
    if (typeof args.inheritSpace === 'boolean') {
        edit.inheritSpace = args.inheritSpace
    }
    if (args.add !== undefined) {
        edit.add = readEditFallback(args.add)
    }
    if (typeof args.remove === 'number') {
        edit.remove = args.remove
    }
    if (args.move && typeof args.move === 'object' && !Array.isArray(args.move)) {
        const move = args.move as Record<string, unknown>
        if (typeof move.from === 'number' && typeof move.to === 'number') {
            edit.move = { from: move.from, to: move.to }
        }
    }
    if (isRecord(args.edits)) {
        Object.assign(edit, fallbacksFromAction(args.edits))
    }
    if (isRecord(args.modelSettings)) {
        if (Array.isArray(args.modelSettings.fallbacks) || args.modelSettings.fallbacks === null) {
            edit.fallbacks = args.modelSettings.fallbacks === null ? [] : args.modelSettings.fallbacks.map(readFallback)
        }
        if (typeof args.modelSettings.useSpaceFallbacks === 'boolean') {
            edit.useSpaceFallbacks = args.modelSettings.useSpaceFallbacks
        }
    }
    return edit
}

export function spaceFallbacksFromAction(args: Record<string, unknown>): SpaceFallbackEdit {
    const edit: SpaceFallbackEdit = {}
    if (Array.isArray(args.fallbacks) || args.fallbacks === null) {
        edit.fallbacks = args.fallbacks === null ? [] : args.fallbacks.map(readFallback)
    }
    if (args.add !== undefined) {
        edit.add = readEditFallback(args.add)
    }
    if (typeof args.remove === 'number') {
        edit.remove = args.remove
    }
    if (args.move && typeof args.move === 'object' && !Array.isArray(args.move)) {
        const move = args.move as Record<string, unknown>
        if (typeof move.from === 'number' && typeof move.to === 'number') {
            edit.move = { from: move.from, to: move.to }
        }
    }
    if (isRecord(args.edits)) {
        Object.assign(edit, spaceFallbacksFromAction(args.edits))
    }
    return edit
}

function rowsOf(fallbacks: ModelFallback[], context: FallbackContext, locked: boolean): FallbackRow[] {
    const names = new Map((context.connections ?? []).map((connection) => [connection.id, connection.name]))
    const models = context.spaceModels?.models ?? []
    return fallbacks.map((item, index) => {
        const listed = models.find((entry) => entry.connectionId === item.connectionId && entry.model === item.model)
        const entry = context.chain?.models.find(entry => entry.connectionId === item.connectionId && entry.model === item.model)
        return {
            index,
            connectionId: item.connectionId,
            model: item.model,
            key: fallbackKey(item.connectionId, item.model),
            label: listed?.name || entry?.displayName || item.model,
            connectionName: names.get(item.connectionId) ?? entry?.connectionName ?? listed?.kindName ?? null,
            canMoveUp: !locked && index > 0,
            canMoveDown: !locked && index < fallbacks.length - 1,
            canRemove: !locked,
        }
    })
}

function readEditFallback(value: unknown): ModelFallback {
    if (typeof value === 'string') {
        const parsed = readFallbackValue(value)
        if (!parsed) {
            throw new DefinitionProblem('Choose a model connection and model for each fallback.')
        }
        return parsed
    }
    return readFallback(value)
}

function readFallback(value: unknown): ModelFallback {
    const record = objectOf(value, 'fallback')
    const connectionId = typeof record.connectionId === 'string' ? record.connectionId : ''
    const model = typeof record.model === 'string' ? record.model.trim() : ''
    if (!connectionId || !model) {
        throw unreadable('fallback')
    }
    return { connectionId, model }
}

function readChainEntry(value: unknown): ModelChainEntry {
    const record = objectOf(value, 'model chain')
    const capabilities = objectOf(record.capabilities, 'capabilities')
    const prices = objectOf(record.prices, 'prices')
    if (!Array.isArray(record.mismatches) || record.mismatches.some((item) => typeof item !== 'string')) {
        throw unreadable('mismatches')
    }
    return {
        connectionId: text(record, 'connectionId'),
        connectionName: text(record, 'connectionName'),
        connectionStatus: text(record, 'connectionStatus'),
        model: text(record, 'model'),
        displayName: text(record, 'displayName'),
        capabilities: {
            tools: capabilities.tools === true,
            vision: capabilities.vision === true,
            contextTokens: whole(capabilities.contextTokens),
            structuredOutput: capabilities.structuredOutput === true,
        },
        prices: {
            input: decimal(prices.input),
            output: decimal(prices.output),
            currency: typeof prices.currency === 'string' ? prices.currency : '',
        },
        privacyMode: typeof record.privacyMode === 'string' ? record.privacyMode : null,
        mismatches: record.mismatches as string[],
    }
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw unreadable(field)
    }
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) {
        throw unreadable(field)
    }
    return value
}

function whole(value: unknown): number | null {
    if (value == null || value === '') {
        return null
    }
    if (typeof value === 'number' && Number.isInteger(value)) {
        return value
    }
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) {
        return Number(value)
    }
    return null
}

function decimal(value: unknown): number | null {
    if (value == null || value === '') {
        return null
    }
    if (typeof value === 'number' && Number.isFinite(value)) {
        return value
    }
    if (typeof value === 'string' && value.trim()) {
        const number = Number(value)
        return Number.isFinite(number) ? number : null
    }
    return null
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}
