// Contract v1 model catalog settings and space model favorites:
// ListSpaceModels, SetModelFavorite, SetModelSettings, ClearModelSettings,
// SetModelVision, and SetModelVoice.
//
// PUT /model-settings replaces all operator capability and pricing overrides together, and
// PUT /models/voice replaces all three voice flags together. Partial edits merge over a fresh
// catalog read so unedited operator settings are preserved, and optional `previous` snapshots
// refuse stale writes before sending. Every wire response is projected field by field and
// rejects secret-like fields.

export const reasoningEffortLevels = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'] as const
export type ReasoningEffortLevel = (typeof reasoningEffortLevels)[number]

export const modelAbilityOverrideFields = [
    'contextSize',
    'maxOutputSize',
    'toolCalling',
    'vision',
    'reasoning',
    'reasoningEfforts',
    'structuredOutput',
    'imageGeneration',
    'embeddings',
] as const
export type ModelAbilityOverrideField = (typeof modelAbilityOverrideFields)[number]

export const modelPriceOverrideFields = [
    'inputPerMillion',
    'outputPerMillion',
    'cachedInputPerMillion',
] as const
export type ModelPriceOverrideField = (typeof modelPriceOverrideFields)[number]

export const modelVoiceFlagFields = [
    'speechToText',
    'textToSpeech',
    'realtimeVoice',
] as const
export type ModelVoiceFlagField = (typeof modelVoiceFlagFields)[number]

export type ModelCatalogCapabilities = {
    contextSize: number | null
    maxOutputSize: number | null
    toolCalling: boolean
    streaming: boolean
    vision: boolean
    visionSetByOperator: boolean
    reasoning: boolean
    reasoningEfforts: string[]
    structuredOutput: boolean
    webSearch: boolean
    imageGeneration: boolean
    embeddings: boolean
    speechToText: boolean
    textToSpeech: boolean
    realtimeVoice: boolean
    voiceSetByOperator: boolean
    pdfInput: boolean
}

export type ModelCatalogPrice = {
    inputPerMillion: number | null
    outputPerMillion: number | null
    cachedInputPerMillion: number | null
    currency: string
}

export type ModelCatalogEntry = {
    model: string
    displayName: string
    capabilities: ModelCatalogCapabilities
    price: ModelCatalogPrice
    privacyMode: string | null
    traits: string[]
    state: string
    lastSeenAt: string
    operatorSet: string[]
}

export type SpaceModelChoice = {
    model: string
    name: string
    connectionId: string | null
    provider: string | null
    kindName: string | null
    reasoningEfforts: string[]
    webSearch: boolean
    favorite: boolean
}

export type UnavailableSpaceModelConnection = {
    connectionId: string
    name: string
    kindName: string
    problem: string
    action: string
}

export type SpaceModelChoicesView = {
    models: SpaceModelChoice[]
    unavailable: UnavailableSpaceModelConnection[]
}

export type ModelAbilitiesOverrides = {
    contextSize: number | null
    maxOutputSize: number | null
    toolCalling: boolean | null
    vision: boolean | null
    reasoning: boolean | null
    reasoningEfforts: ReasoningEffortLevel[] | null
    structuredOutput: boolean | null
    imageGeneration: boolean | null
    embeddings: boolean | null
}

export type ModelPricingOverrides = {
    inputPerMillion: number | null
    outputPerMillion: number | null
    cachedInputPerMillion: number | null
    currency: string | null
}

export type ModelSettingsOverrides = {
    capabilities: ModelAbilitiesOverrides
    pricing: ModelPricingOverrides
}

export type ModelAbilitiesEdit = {
    contextSize?: number | string | null
    maxOutputSize?: number | string | null
    toolCalling?: boolean | null
    vision?: boolean | null
    reasoning?: boolean | null
    reasoningEfforts?: string[] | null
    structuredOutput?: boolean | null
    imageGeneration?: boolean | null
    embeddings?: boolean | null
}

export type ModelPricingEdit = {
    inputPerMillion?: number | string | null
    outputPerMillion?: number | string | null
    cachedInputPerMillion?: number | string | null
    currency?: string | null
}

export type ParsedModelSettingsEdits = {
    capabilities: Partial<ModelAbilitiesOverrides> | null | undefined
    pricing: Partial<ModelPricingOverrides> | null | undefined
}

export type ModelSettingsWireBody = {
    model: string
    capabilities: Record<string, unknown> | null
    pricing: Record<string, unknown> | null
}

export type SetModelFavoriteBody = {
    connectionId: string
    model: string
    favorite: boolean
}

export type SetModelVisionBody = {
    model: string
    readsImages: boolean
}

export type SetModelVoiceBody = {
    model: string
    speechToText: boolean
    textToSpeech: boolean
    realtimeVoice: boolean
}

export type ModelVoiceEdit = Partial<Record<ModelVoiceFlagField, boolean>>

export type CatalogSettingsScopeArgs = {
    account: string
    space: string
}

export type SetModelFavoriteArgs = CatalogSettingsScopeArgs & {
    connectionId?: string
    connection?: string
    model: string
    favorite: boolean
}

export type SetModelSettingsArgs = CatalogSettingsScopeArgs & {
    connectionId?: string
    connection?: string
    model: string
    capabilities?: ModelAbilitiesEdit | null
    pricing?: ModelPricingEdit | null
    previous?: ModelCatalogEntry | null
}

export type ClearModelSettingsArgs = CatalogSettingsScopeArgs & {
    connectionId?: string
    connection?: string
    model: string
    previous?: ModelCatalogEntry | null
}

export type SetModelVisionArgs = CatalogSettingsScopeArgs & {
    connectionId?: string
    connection?: string
    model: string
    readsImages: boolean
    previous?: ModelCatalogEntry | null
}

export type SetModelVoiceArgs = CatalogSettingsScopeArgs & {
    connectionId?: string
    connection?: string
    model: string
    speechToText?: boolean
    textToSpeech?: boolean
    realtimeVoice?: boolean
    previous?: ModelCatalogEntry | null
}

export type PreservedUnknownOverrides = {
    capabilities: Record<string, unknown>
    pricing: Record<string, unknown>
}

export class CatalogSettingsProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'CatalogSettingsProblem'
    }
}

/** Another admin changed an edited model setting while this view was open. Nothing was sent. */
export class StaleModelCatalogSettings extends Error {
    readonly fields: string[]
    readonly current: ModelCatalogEntry

    constructor(fields: string[], current: ModelCatalogEntry) {
        super('Someone else changed these model settings while you were editing. Reload them and try again.')
        this.name = 'StaleModelCatalogSettings'
        this.fields = fields
        this.current = current
    }
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const modelLimit = 200
const int32Limit = 2_147_483_647
const maxPriceDecimalPlaces = 6
const maxPriceSignificantDigits = 15
const currencyPattern = /^[a-zA-Z]{3}$/
const controlPattern = /\p{Cc}/u
const secretField = /(key|secret|token|password|credential|authorization)/i

const effortSet = new Set<string>(reasoningEffortLevels)
const abilityFieldSet = new Set<string>(modelAbilityOverrideFields)
const priceEditFieldSet = new Set<string>([...modelPriceOverrideFields, 'currency'])
const booleanAbilityFields = [
    'toolCalling',
    'vision',
    'reasoning',
    'structuredOutput',
    'imageGeneration',
    'embeddings',
] as const
const sizeAbilityFields = ['contextSize', 'maxOutputSize'] as const

const topLevelSettingFields = new Set<string>([
    ...modelAbilityOverrideFields,
    ...modelPriceOverrideFields,
    'currency',
])

export function catalogConnectionIdOf(args: Record<string, unknown>): string {
    const conn = args.connection
    const connId = args.connectionId
    const hasConn = typeof conn === 'string' && conn.trim().length > 0
    const hasConnId = typeof connId === 'string' && connId.trim().length > 0
    if (hasConn && hasConnId && conn.trim().toLowerCase() !== connId.trim().toLowerCase()) {
        throw new CatalogSettingsProblem('Choose one model connection of this space.')
    }
    const raw = hasConnId ? connId : conn
    if (typeof raw !== 'string') throw new CatalogSettingsProblem('Choose a model connection of this space.')
    const trimmed = raw.trim()
    if (!uuidPattern.test(trimmed) || trimmed === emptyId) {
        throw new CatalogSettingsProblem('Choose a model connection of this space.')
    }
    return trimmed.toLowerCase()
}

export function catalogModelNameOf(value: unknown): string {
    if (typeof value !== 'string') throw new CatalogSettingsProblem('Name the model.')
    const model = value.trim()
    if (!model || controlPattern.test(model) || hasLoneSurrogate(model)) {
        throw new CatalogSettingsProblem('Name the model.')
    }
    if (model.length > modelLimit) {
        throw new CatalogSettingsProblem(`Keep the model name to ${modelLimit} characters.`)
    }
    return model
}

export function setModelFavoriteBodyOf(args: Record<string, unknown>): SetModelFavoriteBody {
    const connectionId = catalogConnectionIdOf(args)
    const model = catalogModelNameOf(args.model)
    if (typeof args.favorite !== 'boolean') {
        throw new CatalogSettingsProblem('Choose whether to favorite this model.')
    }
    return { connectionId, model, favorite: args.favorite }
}

export function setModelVisionBodyOf(args: Record<string, unknown>): SetModelVisionBody {
    const model = catalogModelNameOf(args.model)
    if (typeof args.readsImages !== 'boolean') {
        throw new CatalogSettingsProblem('Choose whether this model reads images.')
    }
    return { model, readsImages: args.readsImages }
}

export function modelVoiceEditsOf(args: Record<string, unknown>): {
    model: string
    edits: ModelVoiceEdit
    complete: boolean
} {
    const model = catalogModelNameOf(args.model)
    const edits: ModelVoiceEdit = {}
    let count = 0
    for (const field of modelVoiceFlagFields) {
        if (!(field in args) || args[field] === undefined) continue
        const value = args[field]
        if (typeof value !== 'boolean') {
            throw new CatalogSettingsProblem(
                'Choose whether this model handles transcription, speech, or live voice.',
            )
        }
        edits[field] = value
        count += 1
    }
    if (count === 0) {
        throw new CatalogSettingsProblem('Choose at least one voice capability to update.')
    }
    return { model, edits, complete: count === modelVoiceFlagFields.length }
}

export function modelSettingsEditsOf(args: Record<string, unknown>): ParsedModelSettingsEdits {
    const hasCapabilities = 'capabilities' in args && args.capabilities !== undefined
    const hasPricing = 'pricing' in args && args.pricing !== undefined
    if (!hasCapabilities && !hasPricing) {
        if (Object.keys(args).some((key) => topLevelSettingFields.has(key) && args[key] !== undefined)) {
            throw new CatalogSettingsProblem(
                "Pass model ability overrides under 'capabilities' and price overrides under 'pricing'.",
            )
        }
        throw new CatalogSettingsProblem('Provide capabilities or pricing settings to save.')
    }
    const capabilities = hasCapabilities ? parseAbilitiesEdit(args.capabilities) : undefined
    const pricing = hasPricing ? parsePricingEdit(args.pricing) : undefined
    return { capabilities, pricing }
}

export function previousCatalogEntryOf(value: unknown, model: string): ModelCatalogEntry | null {
    if (value === undefined || value === null) return null
    let entry: ModelCatalogEntry
    try {
        entry = readModelCatalogEntry(value)
    } catch {
        throw new CatalogSettingsProblem('The previous model settings could not be read.')
    }
    if (entry.model.trim() !== model) {
        throw new CatalogSettingsProblem('The previous model settings belong to another model.')
    }
    return entry
}

export function readSpaceModelChoices(value: unknown): SpaceModelChoicesView {
    const record = objectOf(value, 'space models')
    rejectSecretFieldsDeep(record, 'space models')
    if (!Array.isArray(record.models)) throw unreadable('space models')
    if (!Array.isArray(record.unavailable)) throw unreadable('unavailable connections')
    return {
        models: record.models.map(readSpaceModelChoice),
        unavailable: record.unavailable.map(readUnavailableConnection),
    }
}

export function readModelCatalogList(value: unknown): {
    entries: ModelCatalogEntry[]
    unknownByModel: Map<string, PreservedUnknownOverrides>
} {
    if (!Array.isArray(value)) throw unreadable('model catalog')
    const entries: ModelCatalogEntry[] = []
    const unknownByModel = new Map<string, PreservedUnknownOverrides>()
    for (const item of value) {
        const entry = readModelCatalogEntry(item)
        entries.push(entry)
        unknownByModel.set(entry.model, extractUnknownOverrides(item as Record<string, unknown>, entry.operatorSet))
    }
    return { entries, unknownByModel }
}

export function readModelCatalogEntry(value: unknown): ModelCatalogEntry {
    const record = objectOf(value, 'model catalog entry')
    rejectSecretFieldsDeep(record, 'model catalog entry')
    const capabilities = readCapabilities(record.capabilities)
    const price = readPrice(record.price)
    const operatorSet = readOptionalStringArray(record.operatorSet, 'operatorSet')
    return {
        model: requiredText(record, 'model'),
        displayName: requiredText(record, 'displayName'),
        capabilities,
        price,
        privacyMode: nullableText(record, 'privacyMode'),
        traits: stringArray(record, 'traits'),
        state: requiredText(record, 'state'),
        lastSeenAt: requiredText(record, 'lastSeenAt'),
        operatorSet,
    }
}

/** Extracts the admin-set overrides from a catalog entry using `operatorSet` so provider defaults stay unset. */
export function operatorOverridesOf(entry: ModelCatalogEntry | null): ModelSettingsOverrides {
    const empty: ModelSettingsOverrides = {
        capabilities: {
            contextSize: null,
            maxOutputSize: null,
            toolCalling: null,
            vision: null,
            reasoning: null,
            reasoningEfforts: null,
            structuredOutput: null,
            imageGeneration: null,
            embeddings: null,
        },
        pricing: {
            inputPerMillion: null,
            outputPerMillion: null,
            cachedInputPerMillion: null,
            currency: null,
        },
    }
    if (!entry) return empty
    const set = new Set(entry.operatorSet)
    const cap = entry.capabilities
    const capabilities: ModelAbilitiesOverrides = {
        contextSize: set.has('contextSize') ? cap.contextSize : null,
        maxOutputSize: set.has('maxOutputSize') ? cap.maxOutputSize : null,
        toolCalling: set.has('toolCalling') ? cap.toolCalling : null,
        vision: set.has('vision') ? cap.vision : null,
        reasoning: set.has('reasoning') ? cap.reasoning : null,
        reasoningEfforts: set.has('reasoningEfforts') ? normalizeStoredEfforts(cap.reasoningEfforts) : null,
        structuredOutput: set.has('structuredOutput') ? cap.structuredOutput : null,
        imageGeneration: set.has('imageGeneration') ? cap.imageGeneration : null,
        embeddings: set.has('embeddings') ? cap.embeddings : null,
    }
    const inputPerMillion = set.has('inputPerMillion') ? entry.price.inputPerMillion : null
    const outputPerMillion = set.has('outputPerMillion') ? entry.price.outputPerMillion : null
    const cachedInputPerMillion = set.has('cachedInputPerMillion') ? entry.price.cachedInputPerMillion : null
    const hasOperatorPrice =
        inputPerMillion !== null || outputPerMillion !== null || cachedInputPerMillion !== null
    const pricing: ModelPricingOverrides = {
        inputPerMillion,
        outputPerMillion,
        cachedInputPerMillion,
        currency: hasOperatorPrice ? entry.price.currency.trim().toUpperCase() : null,
    }
    return { capabilities, pricing }
}

/**
 * Merges edited capability and pricing overrides over the server's current operator overrides.
 * Throws StaleModelCatalogSettings when another admin changed an edited (or coupled) field since `previous`.
 */
export function mergeModelSettings(
    model: string,
    currentEntry: ModelCatalogEntry | null,
    previousEntry: ModelCatalogEntry | null,
    edits: ParsedModelSettingsEdits,
    unknownOverrides: PreservedUnknownOverrides = { capabilities: {}, pricing: {} },
): ModelSettingsWireBody {
    const current = operatorOverridesOf(currentEntry)
    const nextCapabilities: ModelAbilitiesOverrides =
        edits.capabilities === null
            ? {
                  contextSize: null,
                  maxOutputSize: null,
                  toolCalling: null,
                  vision: null,
                  reasoning: null,
                  reasoningEfforts: null,
                  structuredOutput: null,
                  imageGeneration: null,
                  embeddings: null,
              }
            : edits.capabilities === undefined
              ? { ...current.capabilities, reasoningEfforts: copyEfforts(current.capabilities.reasoningEfforts) }
              : {
                    ...current.capabilities,
                    ...edits.capabilities,
                    reasoningEfforts:
                        'reasoningEfforts' in edits.capabilities
                            ? copyEfforts(edits.capabilities.reasoningEfforts ?? null)
                            : copyEfforts(current.capabilities.reasoningEfforts),
                }

    // Turning reasoning off clears unedited stored effort levels so the server does not reject them.
    if (
        nextCapabilities.reasoning === false &&
        (edits.capabilities === undefined ||
            edits.capabilities === null ||
            !('reasoningEfforts' in edits.capabilities))
    ) {
        nextCapabilities.reasoningEfforts = null
    }

    const nextPricing: ModelPricingOverrides =
        edits.pricing === null
            ? {
                  inputPerMillion: null,
                  outputPerMillion: null,
                  cachedInputPerMillion: null,
                  currency: null,
              }
            : edits.pricing === undefined
              ? { ...current.pricing }
              : { ...current.pricing, ...edits.pricing }

    // If no operator price remains and currency was not explicitly supplied, clear operator currency.
    const hasNextPrice =
        nextPricing.inputPerMillion !== null ||
        nextPricing.outputPerMillion !== null ||
        nextPricing.cachedInputPerMillion !== null ||
        (edits.pricing !== null && Object.keys(unknownOverrides.pricing).length > 0)
    if (!hasNextPrice && (edits.pricing === undefined || edits.pricing === null || !('currency' in edits.pricing))) {
        nextPricing.currency = null
    }

    if (previousEntry && currentEntry) {
        assertNotStaleSettings(previousEntry, currentEntry, current, edits)
    }

    validateEffectiveReasoningEfforts(currentEntry, nextCapabilities)

    const capWire = buildCapabilitiesWire(
        nextCapabilities,
        edits.capabilities === null ? {} : unknownOverrides.capabilities,
    )
    const priceWire = buildPricingWire(
        nextPricing,
        edits.pricing === null ? {} : unknownOverrides.pricing,
    )
    return {
        model,
        capabilities: capWire,
        pricing: priceWire,
    }
}

export function mergeModelVoice(
    model: string,
    currentEntry: ModelCatalogEntry,
    previousEntry: ModelCatalogEntry | null,
    edits: ModelVoiceEdit,
): SetModelVoiceBody {
    const next: SetModelVoiceBody = {
        model,
        speechToText: edits.speechToText ?? currentEntry.capabilities.speechToText,
        textToSpeech: edits.textToSpeech ?? currentEntry.capabilities.textToSpeech,
        realtimeVoice: edits.realtimeVoice ?? currentEntry.capabilities.realtimeVoice,
    }
    if (previousEntry) {
        const stale: string[] = []
        for (const field of modelVoiceFlagFields) {
            if (!(field in edits)) continue
            const curr = currentEntry.capabilities[field]
            const prev = previousEntry.capabilities[field]
            if (curr !== prev && curr !== next[field]) stale.push(field)
        }
        if (stale.length) throw new StaleModelCatalogSettings(stale, currentEntry)
    }
    return next
}

export function checkStaleModelVision(
    currentEntry: ModelCatalogEntry,
    previousEntry: ModelCatalogEntry,
    readsImages: boolean,
): void {
    const currVision = currentEntry.capabilities.vision
    const prevVision = previousEntry.capabilities.vision
    const currSet = currentEntry.capabilities.visionSetByOperator
    const prevSet = previousEntry.capabilities.visionSetByOperator
    // An explicit “off” and an inherited “off” both have visionSetByOperator=false.
    // Clearing vision removes the override, so compare its source as well as the effective flag.
    const currentOverride = currentEntry.operatorSet.includes('vision') ? currVision : null
    const previousOverride = previousEntry.operatorSet.includes('vision') ? prevVision : null
    if (
        (currVision !== prevVision && currVision !== readsImages) ||
        (currSet !== prevSet && currSet !== readsImages) ||
        (currentOverride !== previousOverride && currentOverride !== (readsImages ? true : null))
    ) {
        throw new StaleModelCatalogSettings(['vision'], currentEntry)
    }
}

function assertNotStaleSettings(
    previousEntry: ModelCatalogEntry,
    currentEntry: ModelCatalogEntry,
    current: ModelSettingsOverrides,
    edits: ParsedModelSettingsEdits,
): void {
    const previous = operatorOverridesOf(previousEntry)
    const stale: string[] = []

    if (edits.capabilities === null) {
        for (const field of modelAbilityOverrideFields) {
            if (!sameOverride(current.capabilities[field], previous.capabilities[field]) && current.capabilities[field] !== null) {
                stale.push(field)
            }
        }
    } else if (edits.capabilities !== undefined) {
        const seenCapabilities: ModelAbilitiesOverrides = {
            ...previous.capabilities,
            ...edits.capabilities,
            reasoningEfforts:
                'reasoningEfforts' in edits.capabilities
                    ? copyEfforts(edits.capabilities.reasoningEfforts ?? null)
                    : copyEfforts(previous.capabilities.reasoningEfforts),
        }
        const checkedCapabilities = new Set<ModelAbilityOverrideField>(
            Object.keys(edits.capabilities) as ModelAbilityOverrideField[],
        )
        // Reasoning and its effort levels are coupled.
        if (checkedCapabilities.has('reasoning') || checkedCapabilities.has('reasoningEfforts')) {
            checkedCapabilities.add('reasoning')
            checkedCapabilities.add('reasoningEfforts')
        }
        for (const field of modelAbilityOverrideFields) {
            if (!checkedCapabilities.has(field)) continue
            const currVal = current.capabilities[field]
            const prevVal = previous.capabilities[field]
            const seenVal = seenCapabilities[field]
            if (!sameOverride(currVal, prevVal) && !sameOverride(currVal, seenVal)) {
                stale.push(field)
            }
        }
    }

    if (edits.pricing === null) {
        for (const field of [...modelPriceOverrideFields, 'currency'] as const) {
            if (current.pricing[field] !== previous.pricing[field] && current.pricing[field] !== null) {
                stale.push(field)
            }
        }
    } else if (edits.pricing !== undefined) {
        const seenPricing: ModelPricingOverrides = {
            ...previous.pricing,
            ...edits.pricing,
        }
        const editedPriceKeys = new Set(Object.keys(edits.pricing))
        const currencyEdited = editedPriceKeys.has('currency')
        for (const field of modelPriceOverrideFields) {
            if (!editedPriceKeys.has(field) && !currencyEdited) continue
            const currVal = current.pricing[field]
            const prevVal = previous.pricing[field]
            const seenVal = seenPricing[field]
            if (currVal !== prevVal && currVal !== seenVal) {
                stale.push(field)
            }
        }
        // Any pricing edit depends on the active currency so a USD edit never saves under EUR.
        const currCurrency = currentEntry.price.currency.trim().toUpperCase()
        const prevCurrency = previousEntry.price.currency.trim().toUpperCase()
        const seenCurrency =
            'currency' in edits.pricing ? (edits.pricing.currency ?? prevCurrency) : prevCurrency
        if (currCurrency !== prevCurrency && currCurrency !== seenCurrency) {
            stale.push('currency')
        }
    }

    if (stale.length) throw new StaleModelCatalogSettings(stale, currentEntry)
}

function validateEffectiveReasoningEfforts(
    currentEntry: ModelCatalogEntry | null,
    nextCapabilities: ModelAbilitiesOverrides,
): void {
    if (!nextCapabilities.reasoningEfforts || nextCapabilities.reasoningEfforts.length === 0) return
    if (nextCapabilities.reasoning === true) return
    if (nextCapabilities.reasoning === false) {
        throw new CatalogSettingsProblem('Choose effort levels only for a model that thinks before answering.')
    }
    // `reasoning` is not overridden by the operator; check what is known from the catalog entry.
    if (!currentEntry || !currentEntry.capabilities.reasoning) {
        throw new CatalogSettingsProblem('Choose effort levels only for a model that thinks before answering.')
    }
}

function buildCapabilitiesWire(
    overrides: ModelAbilitiesOverrides,
    unknown: Record<string, unknown>,
): Record<string, unknown> | null {
    const out: Record<string, unknown> = { ...unknown }
    for (const field of modelAbilityOverrideFields) {
        const value = overrides[field]
        if (value !== null) out[field] = value
    }
    return Object.keys(out).length > 0 ? out : null
}

function buildPricingWire(
    overrides: ModelPricingOverrides,
    unknown: Record<string, unknown>,
): Record<string, unknown> | null {
    const out: Record<string, unknown> = { ...unknown }
    for (const field of modelPriceOverrideFields) {
        const value = overrides[field]
        if (value !== null) out[field] = value
    }
    if (overrides.currency !== null) out.currency = overrides.currency
    return Object.keys(out).length > 0 ? out : null
}

function parseAbilitiesEdit(value: unknown): Partial<ModelAbilitiesOverrides> | null {
    if (value === null) return null
    const record = objectOf(value, 'capabilities', 'The model capabilities could not be read.')
    const names = Object.keys(record)
    if (!names.length) throw new CatalogSettingsProblem('Change a capability setting or pass null to clear them.')
    const unknown = names.find((name) => !abilityFieldSet.has(name) || record[name] === undefined)
    if (unknown) throw new CatalogSettingsProblem(`The capability setting '${unknown}' could not be read.`)

    const edits: Partial<ModelAbilitiesOverrides> = {}
    for (const field of sizeAbilityFields) {
        if (field in record) edits[field] = parseSizeOverride(record[field])
    }
    for (const field of booleanAbilityFields) {
        if (field in record) edits[field] = parseNullableBool(record[field], field)
    }
    if ('reasoningEfforts' in record) {
        edits.reasoningEfforts = parseReasoningEffortsOverride(record.reasoningEfforts)
    }
    return edits
}

function parsePricingEdit(value: unknown): Partial<ModelPricingOverrides> | null {
    if (value === null) return null
    const record = objectOf(value, 'pricing', 'The model pricing could not be read.')
    const names = Object.keys(record)
    if (!names.length) throw new CatalogSettingsProblem('Change a price setting or pass null to clear them.')
    const unknown = names.find((name) => !priceEditFieldSet.has(name) || record[name] === undefined)
    if (unknown) throw new CatalogSettingsProblem(`The pricing setting '${unknown}' could not be read.`)

    const edits: Partial<ModelPricingOverrides> = {}
    for (const field of modelPriceOverrideFields) {
        if (field in record) edits[field] = parsePriceOverride(record[field])
    }
    if ('currency' in record) edits.currency = parseCurrencyOverride(record.currency)
    return edits
}

function parseSizeOverride(value: unknown): number | null {
    if (value === null || (typeof value === 'string' && !value.trim())) return null
    const parsed =
        typeof value === 'string' && /^-?\d+$/.test(value.trim()) ? Number(value.trim()) : value
    if (typeof parsed !== 'number' || !Number.isInteger(parsed) || parsed < 1 || parsed > int32Limit) {
        throw new CatalogSettingsProblem('Enter a size of 1 token or more.')
    }
    return parsed
}

function parseNullableBool(value: unknown, field: string): boolean | null {
    if (value === null) return null
    if (typeof value !== 'boolean') {
        throw new CatalogSettingsProblem(`The capability setting '${field}' could not be read.`)
    }
    return value
}

function parseReasoningEffortsOverride(value: unknown): ReasoningEffortLevel[] | null {
    if (value === null) return null
    if (!Array.isArray(value)) {
        throw new CatalogSettingsProblem(
            'Choose effort levels from minimal, low, medium, high, xhigh and max.',
        )
    }
    const seen = new Set<string>()
    const levels: ReasoningEffortLevel[] = []
    for (const item of value) {
        if (typeof item !== 'string') {
            throw new CatalogSettingsProblem(
                'Choose effort levels from minimal, low, medium, high, xhigh and max.',
            )
        }
        const normalized = item.trim().toLowerCase()
        if (!effortSet.has(normalized)) {
            throw new CatalogSettingsProblem(
                'Choose effort levels from minimal, low, medium, high, xhigh and max.',
            )
        }
        if (!seen.has(normalized)) {
            seen.add(normalized)
            levels.push(normalized as ReasoningEffortLevel)
        }
    }
    return levels.length > 0 ? levels : null
}

function parsePriceOverride(value: unknown): number | null {
    if (value === null || (typeof value === 'string' && !value.trim())) return null
    if (typeof value === 'string') {
        const trimmed = value.trim()
        if (!/^\d+(?:\.\d+)?$/.test(trimmed)) {
            throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
        }
        const [intRaw, fracRaw = ''] = trimmed.split('.')
        const fracTrimmed = fracRaw.replace(/0+$/, '')
        const intTrimmed = intRaw.replace(/^0+/, '')
        if (fracTrimmed.length > maxPriceDecimalPlaces) {
            throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
        }
        if (intTrimmed.length + fracTrimmed.length > maxPriceSignificantDigits) {
            throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
        }
        const parsed = Number(trimmed)
        if (!Number.isFinite(parsed) || parsed < 0) {
            throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
        }
        return Object.is(parsed, -0) ? 0 : parsed
    }
    if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
        throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
    }
    const normalized = Object.is(value, -0) ? 0 : value
    const textValue = String(normalized)
    if (textValue.includes('e') || textValue.includes('E')) {
        throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
    }
    const dot = textValue.indexOf('.')
    const intPart = dot === -1 ? textValue : textValue.slice(0, dot)
    const fracPart = dot === -1 ? '' : textValue.slice(dot + 1)
    if (
        fracPart.length > maxPriceDecimalPlaces ||
        intPart.replace(/^0+/, '').length + fracPart.length > maxPriceSignificantDigits
    ) {
        throw new CatalogSettingsProblem('Enter a price of zero or more per million tokens.')
    }
    return normalized
}

function parseCurrencyOverride(value: unknown): string | null {
    if (value === null || (typeof value === 'string' && !value.trim())) return null
    if (typeof value !== 'string') {
        throw new CatalogSettingsProblem('Enter a three letter currency code, such as USD.')
    }
    const trimmed = value.trim()
    if (!currencyPattern.test(trimmed)) {
        throw new CatalogSettingsProblem('Enter a three letter currency code, such as USD.')
    }
    return trimmed.toUpperCase()
}

function readSpaceModelChoice(value: unknown): SpaceModelChoice {
    const record = objectOf(value, 'space model')
    const connectionId = nullableUuid(record, 'connectionId')
    return {
        model: requiredText(record, 'model'),
        name: requiredText(record, 'name'),
        connectionId,
        provider: nullableText(record, 'provider'),
        kindName: nullableText(record, 'kindName'),
        reasoningEfforts: readOptionalStringArray(record.reasoningEfforts, 'reasoningEfforts'),
        webSearch: optionalFlag(record, 'webSearch'),
        favorite: optionalFlag(record, 'favorite'),
    }
}

function readUnavailableConnection(value: unknown): UnavailableSpaceModelConnection {
    const record = objectOf(value, 'unavailable connection')
    const connectionId = requiredText(record, 'connectionId')
    if (!uuidPattern.test(connectionId) || connectionId === emptyId) {
        throw unreadable('unavailable connectionId')
    }
    return {
        connectionId: connectionId.toLowerCase(),
        name: requiredText(record, 'name'),
        kindName: requiredText(record, 'kindName'),
        problem: requiredText(record, 'problem'),
        action: requiredText(record, 'action'),
    }
}

function readCapabilities(value: unknown): ModelCatalogCapabilities {
    const record = objectOf(value, 'model capabilities')
    return {
        contextSize: nullableInt(record, 'contextSize'),
        maxOutputSize: nullableInt(record, 'maxOutputSize'),
        toolCalling: requiredFlag(record, 'toolCalling'),
        streaming: requiredFlag(record, 'streaming'),
        vision: requiredFlag(record, 'vision'),
        visionSetByOperator: optionalFlag(record, 'visionSetByOperator'),
        reasoning: requiredFlag(record, 'reasoning'),
        reasoningEfforts: stringArray(record, 'reasoningEfforts'),
        structuredOutput: requiredFlag(record, 'structuredOutput'),
        webSearch: requiredFlag(record, 'webSearch'),
        imageGeneration: optionalFlag(record, 'imageGeneration'),
        embeddings: optionalFlag(record, 'embeddings'),
        speechToText: optionalFlag(record, 'speechToText'),
        textToSpeech: optionalFlag(record, 'textToSpeech'),
        realtimeVoice: optionalFlag(record, 'realtimeVoice'),
        voiceSetByOperator: optionalFlag(record, 'voiceSetByOperator'),
        pdfInput: optionalFlag(record, 'pdfInput'),
    }
}

function readPrice(value: unknown): ModelCatalogPrice {
    const record = objectOf(value, 'model price')
    return {
        inputPerMillion: nullableNumber(record, 'inputPerMillion'),
        outputPerMillion: nullableNumber(record, 'outputPerMillion'),
        cachedInputPerMillion: nullableNumber(record, 'cachedInputPerMillion'),
        currency: requiredText(record, 'currency'),
    }
}

function extractUnknownOverrides(
    raw: Record<string, unknown>,
    operatorSet: string[],
): PreservedUnknownOverrides {
    const fields = new Set(operatorSet)
    function preserved(value: unknown): Record<string, unknown> {
        if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
        return Object.fromEntries(Object.entries(value).filter(([name, field]) =>
            fields.has(name) && field != null &&
            !abilityFieldSet.has(name) && !priceEditFieldSet.has(name) && !secretField.test(name) &&
            name !== '__proto__' && name !== 'constructor' && name !== 'prototype',
        ))
    }
    return { capabilities: preserved(raw.capabilities), pricing: preserved(raw.price) }
}

function normalizeStoredEfforts(efforts: string[]): ReasoningEffortLevel[] | null {
    const normalized: ReasoningEffortLevel[] = []
    const seen = new Set<string>()
    for (const item of efforts) {
        const lower = item.trim().toLowerCase()
        if (effortSet.has(lower) && !seen.has(lower)) {
            seen.add(lower)
            normalized.push(lower as ReasoningEffortLevel)
        }
    }
    return normalized.length > 0 ? normalized : null
}

function copyEfforts(value: ReasoningEffortLevel[] | null): ReasoningEffortLevel[] | null {
    return value ? [...value] : null
}

function sameOverride(left: unknown, right: unknown): boolean {
    if (Array.isArray(left) && Array.isArray(right)) {
        return left.length === right.length && left.every((item, index) => item === right[index])
    }
    return left === right
}

function rejectSecretFieldsDeep(value: unknown, field: string): void {
    if (!value || typeof value !== 'object') return
    if (Array.isArray(value)) {
        for (const item of value) rejectSecretFieldsDeep(item, field)
        return
    }
    const record = value as Record<string, unknown>
    for (const name of Object.keys(record)) {
        if (secretField.test(name)) throw unreadable(field)
    }
    for (const child of Object.values(record)) rejectSecretFieldsDeep(child, field)
}

function objectOf(value: unknown, what: string, message?: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw message ? new CatalogSettingsProblem(message) : unreadable(what)
    }
    return value as Record<string, unknown>
}

function requiredText(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value.trim()) throw unreadable(field)
    return value
}

function nullableText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    if (value === null || value === undefined) return null
    if (typeof value !== 'string') throw unreadable(field)
    return value || null
}

function nullableUuid(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    if (value === null || value === undefined) return null
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw unreadable(field)
    }
    return value.toLowerCase()
}

function requiredFlag(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function optionalFlag(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (value === undefined) return false
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function nullableInt(record: Record<string, unknown>, field: string): number | null {
    const value = record[field]
    if (value === null) return null
    const parsed =
        typeof value === 'string' && /^-?(?:0|[1-9]\d*)$/.test(value) ? Number(value) : value
    if (typeof parsed !== 'number' || !Number.isInteger(parsed)) throw unreadable(field)
    return parsed
}

export function catalogNumber(value: unknown): number | undefined {
    const parsed =
        typeof value === 'string' && /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/.test(value) ? Number(value) : value
    return typeof parsed === 'number' && Number.isFinite(parsed) ? parsed : undefined
}

function nullableNumber(record: Record<string, unknown>, field: string): number | null {
    const value = record[field]
    if (value === null) return null
    const parsed = catalogNumber(value)
    if (parsed === undefined) throw unreadable(field)
    return parsed
}

function stringArray(record: Record<string, unknown>, field: string): string[] {
    const value = record[field]
    if (!Array.isArray(value)) throw unreadable(field)
    const out: string[] = []
    for (const item of value) {
        if (typeof item !== 'string') throw unreadable(field)
        out.push(item)
    }
    return out
}

function readOptionalStringArray(value: unknown, field: string): string[] {
    if (value === null || value === undefined) return []
    if (!Array.isArray(value)) throw unreadable(field)
    const out: string[] = []
    for (const item of value) {
        if (typeof item !== 'string') throw unreadable(field)
        out.push(item)
    }
    return out
}

function hasLoneSurrogate(value: string): boolean {
    for (let index = 0; index < value.length; index += 1) {
        const code = value.charCodeAt(index)
        if (code >= 0xd800 && code <= 0xdbff) {
            const next = value.charCodeAt(index + 1)
            if (!(next >= 0xdc00 && next <= 0xdfff)) return true
            index += 1
        } else if (code >= 0xdc00 && code <= 0xdfff) {
            return true
        }
    }
    return false
}

function unreadable(field: string): CatalogSettingsProblem {
    return new CatalogSettingsProblem(`The server’s ${field} could not be read.`)
}
