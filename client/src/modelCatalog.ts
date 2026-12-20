import { filterCatalog, type ModelInfo } from './catalog.ts'
import {
    modelAbilityOverrideFields,
    modelPriceOverrideFields,
    modelVoiceFlagFields,
    operatorOverridesOf,
    type ModelCatalogEntry,
    type SpaceModelChoicesView,
    type ModelAbilitiesEdit,
    type ModelPricingEdit,
    type ModelVoiceEdit,
} from './catalogSettings.ts'

export function catalogFavorites(space: SpaceModelChoicesView | undefined, connection: string) {
    return new Map(
        space?.models
            .filter((item) => item.connectionId === connection)
            .map((item) => [item.model, item.favorite]),
    )
}

export function visibleModels(items: ModelInfo[], query: string, favorites: Map<string, boolean>, only: boolean) {
    const matches = filterCatalog(items, query)
    const first = matches.filter((item) => favorites.get(item.model))
    return only ? first : first.concat(matches.filter((item) => !favorites.get(item.model)))
}

export const abilityLabels = {
    contextSize: 'Context length',
    maxOutputSize: 'Maximum output',
    toolCalling: 'Tool calls',
    vision: 'Image input',
    reasoning: 'Reasoning',
    reasoningEfforts: 'Effort levels',
    structuredOutput: 'Structured output',
    imageGeneration: 'Image generation',
}
export const priceLabels = {
    inputPerMillion: 'Input',
    outputPerMillion: 'Output',
    cachedInputPerMillion: 'Cached input',
}
export const voiceLabels = {
    speechToText: 'Transcription',
    textToSpeech: 'Speech',
    realtimeVoice: 'Live voice',
}

export type ModelDraft = {
    capabilities: ModelAbilitiesEdit
    pricing: ModelPricingEdit
    voice: ModelVoiceEdit
}

export function modelDraft(entry: ModelCatalogEntry): ModelDraft {
    const { capabilities, pricing } = operatorOverridesOf(entry)
    return { capabilities, pricing: { ...pricing, currency: entry.price.currency }, voice: {} }
}

// Keep untouched provider values out of the replacement request. The transport merges
// just these changes with the latest saved overrides, including other admins' edits.
export function modelChange(entry: ModelCatalogEntry, draft: ModelDraft, compatible: boolean) {
    const before = modelDraft(entry)
    const abilities = modelAbilityOverrideFields.filter(
        (key) => String(draft.capabilities[key] ?? '') !== String(before.capabilities[key] ?? ''),
    )
    const prices = [...modelPriceOverrideFields, 'currency' as const].filter(
        (key) => String(draft.pricing[key] ?? '') !== String(before.pricing[key] ?? ''),
    )
    const flags = modelVoiceFlagFields.filter(
        (key) => draft.voice[key] !== undefined && draft.voice[key] !== entry.capabilities[key],
    )
    if (flags.length) {
        return { action: 'setModelVoice', args: Object.fromEntries(flags.map((key) => [key, draft.voice[key]])) }
    }
    if (prices.length) {
        const hasPrice = modelPriceOverrideFields.some((key) => String(draft.pricing[key] ?? '').trim())
        if (!hasPrice && prices.includes('currency')) throw new Error('Enter a price before changing currency.')
        if (hasPrice && !draft.pricing.currency?.trim()) throw new Error('Enter a three letter currency code.')
        const pricing = Object.fromEntries(prices.map((key) => [key, draft.pricing[key]]))
        return { action: 'setModelSettings', args: { pricing } }
    }
    if (!abilities.length) return null
    // The compatible endpoint can force vision on or remove that override. Explicit
    // off is a separate setting, even when the provider reports image support.
    if (compatible && abilities.length === 1 && abilities[0] === 'vision' && draft.capabilities.vision !== false) {
        return { action: 'setModelVision', args: { readsImages: draft.capabilities.vision === true } }
    }
    const capabilities = Object.fromEntries(abilities.map((key) => [key, draft.capabilities[key]]))
    return { action: 'setModelSettings', args: { capabilities } }
}

export function canReset(entry: ModelCatalogEntry) {
    const known: readonly string[] = [...modelAbilityOverrideFields, ...modelPriceOverrideFields]
    return entry.operatorSet.length > 0 && entry.operatorSet.every((field) => known.includes(field))
}
