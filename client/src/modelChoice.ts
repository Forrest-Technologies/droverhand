// The rows a person chooses a model from: what the catalog says about each one, their order and the search.
// Prices and sizes are the catalog's. Nothing is worked out or made up here.

import type { ScreenReaderChoice } from './botModel.ts'
import { supported, type ModelInfo } from './catalog.ts'
import { catalogNumber } from './catalogSettings.ts'
import type { ConversationChoice } from './conversationModel.ts'

export type ModelChoice = {
    /** Two connections can offer the same model, so its id alone does not name a row. */
    key: string
    model: string
    name: string
    facts: string[]
    unavailable: boolean
    /** Words a search also finds, though the row does not show them. */
    terms?: string
}

export const noPrice = 'Price not known'
export const providerDefault = 'Provider default'
export const noLongerOffered = 'No longer offered'
export const typeModel = 'Enter a model ID'
export const typeModelHint = 'Enter the model ID your provider expects.'
export const loadingModels = 'Asking the provider which models it has.'
export const noModels = 'This connection does not list its models. Type the name it expects.'

/** What a catalog entry says about its model, in the order a row shows it, each only when it is known. */
export function modelFacts(entry: Record<string, unknown>): string[] {
    const can = recordOf(entry.capabilities)
    const facts: string[] = []
    if (entry.price !== undefined) facts.push(priceWords(recordOf(entry.price)))
    if (typeof can.contextSize === 'number' && can.contextSize > 0) facts.push(`Holds ${size(can.contextSize)} tokens`)
    if (can.vision === true) facts.push('Reads images')
    if (can.toolCalling === true) facts.push('Calls tools')
    if (can.reasoning === true) facts.push('Reasons')
    if (can.webSearch === true) facts.push('Searches the web')
    if (can.imageGeneration === true) facts.push('Makes images')
    if (can.toolCalling === false) facts.push('Cannot call tools')
    if (typeof entry.privacyMode === 'string' && entry.privacyMode) facts.push(entry.privacyMode)
    if (Array.isArray(entry.traits) && entry.traits.includes('default')) facts.push(providerDefault)
    return facts
}

/** Models still offered come first, then the provider's default, then by name. */
export function modelChoices(items: ModelInfo[]): ModelChoice[] {
    return inOrder(items.map((item): ModelChoice => {
        const unavailable = item.state !== 'available'
        const facts = item.facts ?? []
        return {
            key: item.model,
            model: item.model,
            name: item.displayName || item.model,
            facts: unavailable ? [noLongerOffered, ...facts] : facts,
            unavailable,
            terms: supported(item).join(' '),
        }
    }))
}

/**
 * What the server lets this conversation use, below the bot's own model. Its answer has no facts, so they are given
 * here by conversation key, as each connection's catalog has them.
 */
export function conversationChoices(
    choice: ConversationChoice,
    bot: string,
    facts: ReadonlyMap<string, string[]>,
): ModelChoice[] {
    const factsOf = (model: string, connection?: string) => facts.get(conversationKey(model, connection)) ?? []
    return [{
        key: '',
        model: choice.botModel,
        name: bot ? `${bot}’s own model` : 'Default model',
        facts: [choice.botModelName, ...factsOf(choice.botModel, choice.botModelConnectionId)],
        unavailable: false,
    }, ...inOrder(choice.models.map(({ model, name, connectionId, provider, kindName }) => ({
        key: conversationKey(model, connectionId),
        model,
        name,
        facts: [...(provider || kindName ? [provider || kindName!] : []), ...factsOf(model, connectionId)],
        unavailable: false,
    })))]
}

export function conversationKey(model?: string, connection = ''): string {
    return model ? connection + '/' + model : ''
}

/** The models that can read pictures for a bot, below its own or Off. */
export function readerRows(
    options: { value: string; label: string; detail?: string }[],
    readers: ScreenReaderChoice[] | null | undefined,
    emptyLabel = 'Use this bot’s model',
): ModelChoice[] {
    return options.map(({ value, label, detail }) => {
        const reader = readers?.find(item => item.value === value)
        const missing = !!value && readers != null && !reader
        return {
            key: value,
            model: value ? reader?.model ?? label : '',
            name: value ? label : emptyLabel,
            facts: missing ? [noLongerOffered, ...(detail ? [detail] : [])] : [...(detail ? [detail] : []), ...(reader?.facts ?? [])],
            unavailable: missing,
        }
    })
}

/** A person's favorites go before the others. Both keep their order. */
export function favoritesFirst(rows: ModelChoice[], favorites: ReadonlyMap<string, boolean>): ModelChoice[] {
    const first = (row: ModelChoice) => !row.unavailable && !!favorites.get(row.model)
    return rows.some(first) ? [...rows.filter(first), ...rows.filter(row => !first(row))] : rows
}

function inOrder(rows: ModelChoice[]): ModelChoice[] {
    const rank = (row: ModelChoice) => row.unavailable ? 2 : row.facts.includes(providerDefault) ? 0 : 1
    return rows.map(row => ({ row, rank: rank(row) }))
        .sort((left, right) => left.rank - right.rank || order.compare(left.row.name, right.row.name) ||
            order.compare(left.row.model, right.row.model))
        .map(({ row }) => row)
}

/** A bot can keep a model its connection does not list. That value is shown first, as what it is. */
export function withValue(rows: ModelChoice[], value: string): ModelChoice[] {
    if (!value || rows.some(row => row.key === value)) return rows
    return [{ key: value, model: value, name: value, facts: ['Not in the list of this connection'], unavailable: false },
        ...rows]
}

/** Every word must be in the name, the ID or a fact, in any order and ignoring case. */
export function findModels(rows: ModelChoice[], query: string): ModelChoice[] {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    if (!words.length) return rows
    return rows.filter(row => {
        const text = [row.name, row.model, ...row.facts, row.terms].join('\n').toLowerCase()
        return words.every(word => text.includes(word))
    })
}

/** A model that is no longer offered can be kept, not newly chosen. */
export function canChoose(row: ModelChoice, value?: string): boolean {
    return !row.unavailable || row.key === value
}

export function noMatch(query: string): string {
    return `No model matches “${query.trim()}”.`
}

function priceWords(price: Record<string, unknown>): string {
    const currency = typeof price.currency === 'string' ? price.currency : ''
    const cost = (value: unknown) => {
        const amount = catalogNumber(value)
        return amount === undefined ? null : money(amount, currency)
    }
    const read = cost(price.inputPerMillion)
    const written = cost(price.outputPerMillion)
    if (read && written) return `${read} in, ${written} out per million tokens`
    if (read) return `${read} in per million tokens, out not known`
    if (written) return `${written} out per million tokens, in not known`
    return noPrice
}

// The way usage writes money. A price of less than a cent keeps its digits, or it would read as nothing.
function money(value: number, currency: string): string {
    const maximumFractionDigits = value < 0.01 ? 6 : 3
    return `${currency} ${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits })}`.trim()
}

function size(tokens: number): string {
    return tokens > 10_000 ? Math.round(tokens / 1000).toLocaleString() + 'k' : tokens.toLocaleString()
}

const order = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true })

function recordOf(value: unknown): Record<string, unknown> {
    return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}
