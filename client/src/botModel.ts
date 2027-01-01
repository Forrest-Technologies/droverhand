// Contract v1 bot model capabilities: typed draft fields, inherited defaults, explicit clears,
// and the settings a known catalog model can honor. Screens bind to the projection; save still
// goes through the definition draft so fallbacks and unedited nested fields stay stored.

import type { Connection } from './client.ts'
import { modelFacts } from './modelChoice.ts'
import {
    type BotDefinition,
    type DefinitionEdits,
    type DefinitionLocks,
    type ModelFallback,
    type ModelSettings,
    type ModelSettingsEdit,
    type ScreenReader,
    DefinitionProblem,
    modelLimit,
    outputTokenLimit,
    previewDefinition,
} from './botDefinition.ts'

export const effortLimit = 32
export const leftToModel = 'Left to the model'
export const followsDefaultLabel = 'Space default'
export const ownDefaultLabel = "This bot's own"
export const useDefaultLabel = 'Use the space default'
export const unknownModelNotice =
    "DroverHand does not know this model's capabilities. Only settings shared by every model are shown."
export const readersNotKnown = 'The models that can read the screen are not known yet.'
export const noReaders =
    'This model cannot see images, and no model of this space is listed as reading them, so no other model can read the screen for this bot.'
export const imageReadersNotKnown = 'Couldn’t load chat image readers. Retry to load them.'
export const noImageReaders =
    'No model in this space is listed as reading images. Connect a model that can read images to describe pictures in chat.'
export const imageReaderInactive =
    'This model reads pictures itself. The saved chat image reader stays until you turn it Off.'
export const imageReaderUnavailable =
    'The saved chat image reader is no longer listed. Choose another model that can read images, or turn it Off.'
export const imageReaderUnavailableEmpty =
    'The saved chat image reader is no longer listed. Connect a model that can read images, or turn it Off.'
export const imageReaderNeeded =
    'This model can’t read images. Choose a vision model to describe pictures for it. The selected provider receives each picture and may charge for it. The conversation stays with this bot’s model.'
export const imageReaderUnknown =
    'If this model can’t read images, choose a vision model to describe pictures for it. The selected provider receives each picture and may charge for it. The conversation stays with this bot’s model.'
export const needsScreen = 'This setting applies when the bot has a screen. Turn on Desktop in the Sandbox section first.'
export const ownModelSees = 'Its own model'
export const ownModelBlind = 'Its own model (cannot read images)'

export const webSearchModes = ['off', 'automatic', 'on'] as const
export type WebSearchMode = (typeof webSearchModes)[number]

export type ModelCapabilities = {
    reasoningEfforts: string[]
    webSearch: boolean
    structuredOutput: boolean
    vision: boolean
    toolCalling: boolean
    maxOutputSize?: number
    contextSize?: number
}

export type CatalogModel = {
    model: string
    displayName: string
    state: string
    lastSeenAt: string
    traits: string[]
    facts?: string[]
    capabilities: ModelCapabilities
}

export type SpaceModel = {
    connectionId: string | null
    model: string
    name: string
    favorite: boolean
    reasoningEfforts: string[]
    webSearch: boolean
    kindName: string | null
    provider: string | null
}

export type SpaceModelChoices = {
    models: SpaceModel[]
    unavailable: { connectionId: string; name: string; reason: string }[]
}

export type SpaceModelDefault = {
    modelConnectionId: string | null
    model: string | null
    sandboxDesktop: boolean
    sandboxChangeable: boolean
}

export type ScreenReaderChoice = {
    connectionId: string
    connectionName: string
    model: string
    displayName: string
    value: string
    facts?: string[]
}

export type ModelField<T> = {
    value: T
    inherited: boolean
    shown: boolean
}

export type ModelProjection = {
    modelConnectionId: string
    model: string
    followsSpaceDefault: boolean | null
    unknownModel: boolean
    unknownNotice: string | null
    temperature: ModelField<number | null> & { text: string }
    maxOutputTokens: ModelField<number | null> & { text: string; hint: string | null }
    reasoningEffort: ModelField<string | null> & { options: { value: string; label: string }[] }
    webSearch: ModelField<string> & { options: { value: string; label: string }[] }
    structuredOutput: ModelField<boolean>
    imageReader: {
        shown: boolean
        valueKey: string
        options: { value: string; label: string; detail?: string }[]
        hint: string
        readersKnown: boolean
        unavailable: boolean
        inactive: boolean
        noReaders: boolean
    }
    screenReader: ModelField<ScreenReader | null> & {
        valueKey: string
        options: { value: string; label: string; detail?: string }[]
        readersKnown: boolean
        needsScreen: boolean
        hint: string
        locked: boolean
    }
    capabilities: ModelCapabilities | null
}

export type ModelContext = {
    catalog?: CatalogModel[] | null
    connections?: Connection[]
    readers?: ScreenReaderChoice[] | null
    spaceDefault?: SpaceModelDefault
    locks?: DefinitionLocks
}

export type ModelEdit = {
    modelConnectionId?: string
    model?: string
    temperature?: number | string | null
    maxOutputTokens?: number | string | null
    reasoningEffort?: string | null
    webSearch?: string | null
    structuredOutput?: boolean
    screenReader?: ScreenReader | string | null
    useSpaceDefault?: boolean
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const webSearchLabels: Record<WebSearchMode, string> = { off: 'Off', automatic: 'When needed', on: 'Always' }

export function readerValue(connectionId: string, model: string): string {
    return `${connectionId}/${model}`
}

export function readReaderValue(value: string): ScreenReader | null {
    const cut = value.indexOf('/')
    if (cut <= 0) return null
    const connectionId = value.slice(0, cut)
    const model = value.slice(cut + 1)
    if (!uuidPattern.test(connectionId) || connectionId === emptyId || !model) return null
    return { modelConnectionId: connectionId, model }
}

export function isChatModel(entry: Pick<CatalogModel, 'state' | 'traits'>): boolean {
    return entry.state === 'available' && !entry.traits.includes('voice-only')
}

export function readCatalogModels(value: unknown): CatalogModel[] {
    if (!Array.isArray(value)) throw unreadable('catalog')
    return value.map(readCatalogModel)
}

export function readSpaceModels(value: unknown): SpaceModelChoices {
    const record = objectOf(value, 'space models')
    if (!Array.isArray(record.models)) throw unreadable('space models')
    const unavailable = Array.isArray(record.unavailable) ? record.unavailable.map(readUnavailable) : []
    return { models: record.models.map(readSpaceModel), unavailable }
}

export function readSpaceModelDefault(value: unknown): SpaceModelDefault | undefined {
    if (!value || typeof value !== 'object') return undefined
    const root = value as Record<string, unknown>
    const record = root.defaults && typeof root.defaults === 'object' ? (root.defaults as Record<string, unknown>) : root
    const connection = record.modelConnectionId
    const model = record.model
    if (connection != null && typeof connection !== 'string') return undefined
    if (model != null && typeof model !== 'string') return undefined
    return {
        modelConnectionId: typeof connection === 'string' && connection ? connection : null,
        model: typeof model === 'string' && model ? model : null,
        sandboxDesktop: record.sandboxDesktop === true,
        sandboxChangeable: record.sandboxChangeable !== false,
    }
}

export function knownEntry(catalog: CatalogModel[] | null | undefined, model: string): CatalogModel | null {
    if (!catalog) return null
    return catalog.find((entry) => entry.model === model) ?? null
}

export function knownCapabilities(catalog: CatalogModel[] | null | undefined, model: string): ModelCapabilities | null {
    return knownEntry(catalog, model)?.capabilities ?? null
}

export function modelSeesImages(catalog: CatalogModel[] | null | undefined, model: string): boolean | null {
    if (catalog == null) return null
    return knownEntry(catalog, model)?.capabilities.vision ?? false
}

export function followsSpaceModel(
    bot: Pick<BotDefinition, 'modelConnectionId' | 'model'>,
    spaceDefault?: SpaceModelDefault,
): boolean | null {
    if (!spaceDefault?.modelConnectionId || !spaceDefault.model) return null
    return bot.modelConnectionId === spaceDefault.modelConnectionId && bot.model === spaceDefault.model
}

export function keepWhatModelSupports(settings: ModelSettings, known: ModelCapabilities | null): ModelSettings {
    if (!known) return copySettings(settings)
    const effort = settings.reasoningEffort
    const effortFits =
        effort == null || known.reasoningEfforts.some((level) => level.toLowerCase() === effort.toLowerCase())
    return {
        ...copySettings(settings),
        reasoningEffort: effortFits ? effort : null,
        webSearch: known.webSearch ? settings.webSearch : 'off',
        structuredOutput: known.structuredOutput ? settings.structuredOutput : false,
    }
}

export function capabilityProblem(
    settings: ModelSettings,
    known: ModelCapabilities | null,
    name: string,
): string | null {
    if (!known) return null
    if (settings.maxOutputTokens != null && known.maxOutputSize != null && settings.maxOutputTokens > known.maxOutputSize) {
        return `${name} writes at most ${known.maxOutputSize} tokens in one answer.`
    }
    if (settings.reasoningEffort) {
        const effort = settings.reasoningEffort
        if (!known.reasoningEfforts.some((level) => level.toLowerCase() === effort.toLowerCase())) {
            return known.reasoningEfforts.length === 0
                ? `${name} has no reasoning effort to set.`
                : `${name} takes these reasoning efforts: ${known.reasoningEfforts.join(', ')}.`
        }
    }
    if (settings.webSearch !== 'off' && !known.webSearch) return `${name} has no built-in web search.`
    if (settings.structuredOutput && !known.structuredOutput) return `${name} does not support structured output.`
    return null
}

export function screenReaderProblem(
    reader: ScreenReader | null,
    readers: ScreenReaderChoice[] | null | undefined,
): string | null {
    if (!reader) return null
    if (!uuidPattern.test(reader.modelConnectionId) || reader.modelConnectionId === emptyId) {
        return 'Choose a model connection of this space to read the screen, or let the bot\'s own model do it.'
    }
    const model = reader.model.trim()
    if (!model || model.length > modelLimit) return "Choose a model to read the screen, or let the bot's own model do it."
    if (readers == null) return null
    const match = readers.find((choice) => choice.connectionId === reader.modelConnectionId && choice.model === model)
    if (!match) {
        return `DroverHand does not know whether ${model} can read images, so it cannot read the screen. Choose a model its connection lists as reading images.`
    }
    return null
}

export function imageReaderProblem(
    reader: ModelFallback | null | undefined,
    readers: ScreenReaderChoice[] | null | undefined,
): string | null {
    if (!reader) return null
    if (!uuidPattern.test(reader.connectionId) || reader.connectionId === emptyId) {
        return 'Choose a model connection of this space to read chat pictures, or turn the chat image reader off.'
    }
    const model = reader.model.trim()
    if (!model || model.length > modelLimit) {
        return 'Choose a model to read chat pictures, or turn the chat image reader off.'
    }
    if (readers == null) return null
    const match = readers.find((choice) => choice.connectionId === reader.connectionId && choice.model === model)
    if (!match) {
        return `DroverHand does not know whether ${model} can read images, so it cannot describe chat pictures. Choose a model its connection lists as reading images, or turn the reader off.`
    }
    return null
}

export function readerChoices(
    connections: Connection[],
    catalogs: Record<string, CatalogModel[]>,
): ScreenReaderChoice[] {
    const found: ScreenReaderChoice[] = []
    const ordered = [...connections].sort((left, right) => left.name.localeCompare(right.name, undefined, { sensitivity: 'base' }))
    for (const connection of ordered) {
        const listed = catalogs[connection.id] ?? []
        const vision = listed
            .filter((entry) => isChatModel(entry) && entry.capabilities.vision)
            .sort((left, right) => left.displayName.localeCompare(right.displayName, undefined, { sensitivity: 'base' }))
        for (const entry of vision) {
            found.push({
                connectionId: connection.id,
                connectionName: connection.name,
                model: entry.model,
                displayName: entry.displayName,
                value: readerValue(connection.id, entry.model),
                ...(entry.facts && { facts: entry.facts }),
            })
        }
    }
    return found
}

export function projectModel(bot: BotDefinition, context: ModelContext = {}): ModelProjection {
    const catalog = context.catalog
    const known = knownCapabilities(catalog, bot.model)
    const unknownModel = catalog != null && known == null
    const sees = modelSeesImages(catalog, bot.model)
    const readers = context.readers
    const image = bot.modelSettings.imageReader
    const imageStored = image ? { modelConnectionId: image.connectionId, model: image.model } : null
    const imageOptions = readerOptions(imageStored, readers, sees)
    imageOptions[0] = { value: '', label: 'Off' }
    const imageChosen =
        image && readers
            ? readers.find((choice) => choice.connectionId === image.connectionId && choice.model === image.model)
            : undefined
    const imageUnavailable = !!image && readers != null && !imageChosen
    const imageNoReaders = readers != null && readers.length === 0 && sees !== true
    const reader = bot.sandboxSettings.screenReader
    const locked = readerLocked(context.locks, context.spaceDefault)
    const shownReader =
        reader != null || (sees === false && (bot.sandboxSettings.desktop || (readers != null && readers.length > 0)))
    const chosen =
        reader && readers
            ? readers.find((choice) => choice.connectionId === reader.modelConnectionId && choice.model === reader.model)
            : undefined
    return {
        modelConnectionId: bot.modelConnectionId,
        model: bot.model,
        followsSpaceDefault: followsSpaceModel(bot, context.spaceDefault),
        unknownModel,
        unknownNotice: unknownModel ? unknownModelNotice : null,
        temperature: {
            value: bot.modelSettings.temperature,
            text: bot.modelSettings.temperature == null ? '' : String(bot.modelSettings.temperature),
            inherited: bot.modelSettings.temperature == null,
            shown: true,
        },
        maxOutputTokens: {
            value: bot.modelSettings.maxOutputTokens,
            text: bot.modelSettings.maxOutputTokens == null ? '' : String(bot.modelSettings.maxOutputTokens),
            inherited: bot.modelSettings.maxOutputTokens == null,
            shown: true,
            hint: known?.maxOutputSize != null ? `This model writes at most ${known.maxOutputSize}.` : null,
        },
        reasoningEffort: {
            value: bot.modelSettings.reasoningEffort,
            inherited: bot.modelSettings.reasoningEffort == null,
            shown: (known?.reasoningEfforts.length ?? 0) > 0,
            options:
                known && known.reasoningEfforts.length > 0
                    ? [{ value: '', label: leftToModel }, ...known.reasoningEfforts.map((effort) => ({ value: effort, label: effort }))]
                    : [],
        },
        webSearch: {
            value: bot.modelSettings.webSearch,
            inherited: bot.modelSettings.webSearch === 'off',
            shown: known?.webSearch === true,
            options: webSearchModes.map((mode) => ({ value: mode, label: webSearchLabels[mode] })),
        },
        structuredOutput: {
            value: bot.modelSettings.structuredOutput,
            inherited: bot.modelSettings.structuredOutput === false,
            shown: known?.structuredOutput === true,
        },
        imageReader: {
            shown: sees !== true || !!image,
            valueKey: image ? readerValue(image.connectionId, image.model) : '',
            options: imageOptions,
            hint: imageReaderHint(sees, image, readers, imageChosen, imageUnavailable, imageNoReaders, unknownModel),
            readersKnown: readers != null,
            unavailable: imageUnavailable,
            inactive: sees === true && !!image,
            noReaders: imageNoReaders,
        },
        screenReader: {
            value: reader,
            valueKey: reader ? readerValue(reader.modelConnectionId, reader.model) : '',
            inherited: reader == null,
            shown: shownReader,
            readersKnown: readers != null,
            needsScreen: !bot.sandboxSettings.desktop,
            locked,
            hint:
                reader == null
                    ? 'This model cannot see images. Choose a model that can describe each screenshot and tell the bot where to click.'
                    : `The bot gets a written description of each screenshot. This is slower and less precise than using a model that can see images. Each screenshot also makes a call to ${chosen?.displayName ?? reader.model}.`,
            options: readerOptions(reader, readers, sees),
        },
        capabilities: known,
    }
}

export function modelEditsFrom(edit: ModelEdit, spaceDefault?: SpaceModelDefault): DefinitionEdits {
    const edits: DefinitionEdits = {}
    if (edit.useSpaceDefault) {
        if (!spaceDefault?.modelConnectionId || !spaceDefault.model) {
            throw new DefinitionProblem('This space leaves the model to each bot.')
        }
        edits.modelConnectionId = spaceDefault.modelConnectionId
        edits.model = spaceDefault.model
    }
    if (edit.modelConnectionId !== undefined) edits.modelConnectionId = edit.modelConnectionId
    if (edit.model !== undefined) edits.model = edit.model
    const settings: ModelSettingsEdit = {}
    if ('temperature' in edit) settings.temperature = edit.temperature ?? null
    if ('maxOutputTokens' in edit) settings.maxOutputTokens = edit.maxOutputTokens ?? null
    if ('reasoningEffort' in edit) settings.reasoningEffort = emptyToNull(edit.reasoningEffort?.trim() ?? '')
    if ('webSearch' in edit) settings.webSearch = clearedSearch(edit.webSearch)
    if ('structuredOutput' in edit) settings.structuredOutput = edit.structuredOutput === true
    if (Object.keys(settings).length > 0) edits.modelSettings = settings
    if ('screenReader' in edit) {
        edits.sandboxSettings = { screenReader: readScreenReader(edit.screenReader) }
    }
    return edits
}

export function applyModelChoice(
    saved: BotDefinition,
    edits: DefinitionEdits,
    choice: { modelConnectionId?: string; model?: string; catalog?: CatalogModel[] | null; defaultModel?: string | null },
): DefinitionEdits {
    const next: DefinitionEdits = { ...edits, modelSettings: { ...edits.modelSettings } }
    if (choice.modelConnectionId !== undefined) next.modelConnectionId = choice.modelConnectionId
    if (choice.model !== undefined) next.model = choice.model
    else if (choice.modelConnectionId !== undefined && choice.modelConnectionId !== saved.modelConnectionId) {
        const catalog = choice.catalog ?? []
        next.model =
            choice.defaultModel?.trim() ||
            catalog.find((entry) => isChatModel(entry))?.model ||
            previewDefinition(saved, edits).model
    }
    return applyKnownCapabilities(saved, next, choice.catalog)
}

export function applyKnownCapabilities(
    saved: BotDefinition,
    edits: DefinitionEdits,
    catalog: CatalogModel[] | null | undefined,
): DefinitionEdits {
    const preview = previewDefinition(saved, edits)
    const known = knownCapabilities(catalog, preview.model)
    if (!known) return edits
    const kept = keepWhatModelSupports(preview.modelSettings, known)
    if (sameSettings(preview.modelSettings, kept)) return edits
    return {
        ...edits,
        modelSettings: {
            ...edits.modelSettings,
            reasoningEffort: kept.reasoningEffort,
            webSearch: kept.webSearch,
            structuredOutput: kept.structuredOutput,
        },
    }
}

export function mergeModelEdits(saved: DefinitionEdits, extra: DefinitionEdits): DefinitionEdits {
    return {
        ...saved,
        ...extra,
        modelSettings: extra.modelSettings ? { ...saved.modelSettings, ...extra.modelSettings } : saved.modelSettings,
        sandboxSettings: extra.sandboxSettings ? { ...saved.sandboxSettings, ...extra.sandboxSettings } : saved.sandboxSettings,
    }
}

export function modelSaveProblem(
    saved: BotDefinition,
    edits: DefinitionEdits,
    context: ModelContext = {},
): string | null {
    let preview: BotDefinition
    try {
        preview = previewDefinition(saved, edits)
    } catch (error) {
        if (error instanceof DefinitionProblem) return error.message
        throw error
    }
    const effort = preview.modelSettings.reasoningEffort
    if (effort && effort.length > effortLimit) return `A reasoning effort is one word of up to ${effortLimit} characters.`
    if (preview.modelSettings.maxOutputTokens != null) {
        const tokens = preview.modelSettings.maxOutputTokens
        if (!Number.isInteger(tokens) || tokens < 1 || tokens > outputTokenLimit) {
            return 'Enter a whole number from 1 to 1,000,000 tokens.'
        }
    }
    const known = knownCapabilities(context.catalog, preview.model)
    const named = knownEntry(context.catalog, preview.model)?.displayName ?? preview.model
    const capability = capabilityProblem(preview.modelSettings, known, named)
    if (capability) return capability
    if (edits.sandboxSettings && 'screenReader' in edits.sandboxSettings) {
        if (readerLocked(context.locks, context.spaceDefault) && preview.sandboxSettings.screenReader) {
            return 'This space keeps bots without a screen. An owner or admin can change that under Bot defaults.'
        }
        const screen = screenReaderProblem(preview.sandboxSettings.screenReader, context.readers)
        if (screen) return screen
    }
    if (edits.modelSettings && 'imageReader' in edits.modelSettings) {
        return imageReaderProblem(preview.modelSettings.imageReader, context.readers)
    }
    return null
}

function imageReaderHint(
    sees: boolean | null,
    image: ModelFallback | null | undefined,
    readers: ScreenReaderChoice[] | null | undefined,
    chosen: ScreenReaderChoice | undefined,
    unavailable: boolean,
    noReadersListed: boolean,
    unknownModel: boolean,
): string {
    if (readers == null) return imageReadersNotKnown
    if (sees === true && image) return imageReaderInactive
    if (unavailable) return readers.length === 0 ? imageReaderUnavailableEmpty : imageReaderUnavailable
    if (noReadersListed) return noImageReaders
    if (chosen) {
        return `Each new chat picture goes to ${chosen.displayName} for a description. The selected provider receives the picture and may charge for it. The conversation stays with this bot’s model.`
    }
    if (unknownModel || sees == null) return imageReaderUnknown
    if (sees === false) return imageReaderNeeded
    return imageReaderUnknown
}

function readerLocked(locks?: DefinitionLocks, spaceDefault?: SpaceModelDefault): boolean {
    if (locks && !locks.sandboxChangeable && !locks.sandboxDesktop) return true
    if (spaceDefault && !spaceDefault.sandboxChangeable && !spaceDefault.sandboxDesktop) return true
    return false
}

function readerOptions(
    stored: ScreenReader | null,
    readers: ScreenReaderChoice[] | null | undefined,
    sees: boolean | null,
): { value: string; label: string; detail?: string }[] {
    const options: { value: string; label: string; detail?: string }[] = [
        { value: '', label: sees === false ? ownModelBlind : ownModelSees },
    ]
    if (stored && !(readers ?? []).some((choice) => choice.connectionId === stored.modelConnectionId && choice.model === stored.model)) {
        options.push({ value: readerValue(stored.modelConnectionId, stored.model), label: stored.model })
    }
    for (const reader of readers ?? []) {
        options.push({ value: reader.value, label: reader.displayName, detail: reader.connectionName })
    }
    return options
}

function readCatalogModel(value: unknown): CatalogModel {
    const record = objectOf(value, 'model')
    const capabilities = objectOf(record.capabilities, 'capabilities')
    const efforts = Array.isArray(capabilities.reasoningEfforts)
        ? capabilities.reasoningEfforts.filter((item): item is string => typeof item === 'string')
        : []
    const model: CatalogModel = {
        model: text(record, 'model'),
        displayName: text(record, 'displayName'),
        state: text(record, 'state'),
        lastSeenAt: typeof record.lastSeenAt === 'string' ? record.lastSeenAt : '',
        traits: Array.isArray(record.traits) ? record.traits.filter((item): item is string => typeof item === 'string') : [],
        facts: modelFacts(record),
        capabilities: {
            reasoningEfforts: efforts,
            webSearch: capabilities.webSearch === true,
            structuredOutput: capabilities.structuredOutput === true,
            vision: capabilities.vision === true,
            toolCalling: capabilities.toolCalling === true,
        },
    }
    const contextSize = whole(capabilities.contextSize)
    const maxOutputSize = whole(capabilities.maxOutputSize)
    if (contextSize != null) model.capabilities.contextSize = contextSize
    if (maxOutputSize != null) model.capabilities.maxOutputSize = maxOutputSize
    return model
}

function readSpaceModel(value: unknown): SpaceModel {
    const record = objectOf(value, 'space model')
    return {
        connectionId: typeof record.connectionId === 'string' && record.connectionId ? record.connectionId : null,
        model: text(record, 'model'),
        name: text(record, 'name'),
        favorite: record.favorite === true,
        reasoningEfforts: Array.isArray(record.reasoningEfforts)
            ? record.reasoningEfforts.filter((item): item is string => typeof item === 'string')
            : [],
        webSearch: record.webSearch === true,
        kindName: typeof record.kindName === 'string' && record.kindName ? record.kindName : null,
        provider: typeof record.provider === 'string' && record.provider ? record.provider : null,
    }
}

function readUnavailable(value: unknown): { connectionId: string; name: string; reason: string } {
    const record = objectOf(value, 'unavailable connection')
    return {
        connectionId: typeof record.connectionId === 'string' ? record.connectionId : typeof record.id === 'string' ? record.id : '',
        name: typeof record.name === 'string' ? record.name : '',
        reason: typeof record.reason === 'string' ? record.reason : typeof record.problem === 'string' ? record.problem : '',
    }
}

function readScreenReader(value: ScreenReader | string | null | undefined): ScreenReader | null {
    if (value == null || value === '') return null
    if (typeof value === 'string') {
        const reader = readReaderValue(value)
        if (!reader) throw new DefinitionProblem("Choose a model to read the screen, or let the bot's own model do it.")
        return reader
    }
    return { modelConnectionId: value.modelConnectionId, model: value.model.trim() }
}

function clearedSearch(value: string | null | undefined): string {
    if (value == null || value === '') return 'off'
    return value
}

function copySettings(settings: ModelSettings): ModelSettings {
    return {
        ...settings,
        fallbacks: settings.fallbacks.map((item) => ({ ...item })),
    }
}

function sameSettings(left: ModelSettings, right: ModelSettings): boolean {
    return (
        left.reasoningEffort === right.reasoningEffort &&
        left.webSearch === right.webSearch &&
        left.structuredOutput === right.structuredOutput
    )
}

function emptyToNull(value: string): string | null {
    return value.length === 0 ? null : value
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

function whole(value: unknown): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number' && Number.isInteger(value)) return value
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    return null
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
