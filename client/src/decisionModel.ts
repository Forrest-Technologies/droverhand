// Contract v1 decision model: the space's one connection, the kinds this server offers, and the
// fast computer use opt-in. Every answer is projected field by field, so nothing the client did
// not ask for, a key included, reaches a screen.

export class DecisionModelProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'DecisionModelProblem'
    }
}

export type DecisionModelKind = {
    kind: string
    displayName: string
    /** `required` or `optional`. */
    keyRule: string
    /** `fixed` needs nothing, `address` needs a server address, `account` needs a provider account id. */
    addressRule: string
    defaultModel: string | null
    modelChoices: string[]
    addressLabel: string | null
    keyLabel: string | null
}

export type DecisionModel = {
    kind: string
    displayName: string
    address: string | null
    /** The provider's account id. The wire calls it `account`, which a request here already uses. */
    accountId: string | null
    model: string
    hasKey: boolean
    /** `pending`, `ready` or `failed`. Only a ready model is used. */
    status: string
    testedAt: string | null
    lastError: string | null
    inputPricePerMillion: number | null
}

export type DecisionModelState = {
    connection: DecisionModel | null
    /** Enabled rules written as a sentence, which stop being checked if the connection goes. */
    judgedRules: number
    judgedRulesAllowed: boolean
    fastComputerUse: boolean
    fastComputerUseAllowed: boolean
    kinds: DecisionModelKind[]
}

export type DecisionModelTest = {
    succeeded: boolean
    failure: string | null
    message: string
    connection: DecisionModel
}

export function readDecisionModelState(value: unknown): DecisionModelState {
    const record = objectOf(value, 'decision model')
    if (!Array.isArray(record.kinds)) throw unreadable('kinds')
    const judgedRules = numberOf(record.judgedRules)
    if (judgedRules === null) throw unreadable('judgedRules')
    return {
        connection: record.connection === null ? null : readDecisionModel(record.connection),
        judgedRules,
        judgedRulesAllowed: flag(record, 'judgedRulesAllowed'),
        // The contract lets a server leave these two out, which means off.
        fastComputerUse: record.fastComputerUse === true,
        fastComputerUseAllowed: record.fastComputerUseAllowed === true,
        kinds: record.kinds.map(readKind),
    }
}

export function readDecisionModel(value: unknown): DecisionModel {
    const record = objectOf(value, 'decision model')
    return {
        kind: text(record, 'kind'),
        displayName: text(record, 'displayName'),
        address: optionalText(record, 'address'),
        accountId: optionalText(record, 'account'),
        model: text(record, 'model'),
        hasKey: flag(record, 'hasKey'),
        status: text(record, 'status'),
        testedAt: optionalText(record, 'testedAt'),
        lastError: optionalText(record, 'lastError'),
        inputPricePerMillion: numberOf(record.inputPricePerMillion),
    }
}

export function readDecisionModelTest(value: unknown): DecisionModelTest {
    const record = objectOf(value, 'decision model test')
    return {
        succeeded: flag(record, 'succeeded'),
        failure: optionalText(record, 'failure'),
        message: text(record, 'message'),
        connection: readDecisionModel(record.connection),
    }
}

export function readFastComputerUse(value: unknown): { enabled: boolean } {
    return { enabled: flag(objectOf(value, 'fast computer use'), 'enabled') }
}

/** A blank price is no price. The server takes 0 to 1,000,000. */
export function priceOf(value: unknown): number | null {
    if (value === undefined || value === null || (typeof value === 'string' && !value.trim())) return null
    const price = numberOf(value)
    if (price === null || price < 0 || price > 1_000_000) {
        throw new DecisionModelProblem('Give the price as a number from 0 to 1,000,000.')
    }
    return price
}

function readKind(value: unknown): DecisionModelKind {
    const record = objectOf(value, 'kinds')
    const choices = record.modelChoices
    return {
        kind: text(record, 'kind'),
        displayName: text(record, 'displayName'),
        keyRule: text(record, 'keyRule'),
        addressRule: text(record, 'addressRule'),
        defaultModel: optionalText(record, 'defaultModel'),
        modelChoices: Array.isArray(choices) ? choices.filter((item): item is string => typeof item === 'string') : [],
        addressLabel: optionalText(record, 'addressLabel'),
        keyLabel: optionalText(record, 'keyLabel'),
    }
}

function numberOf(value: unknown): number | null {
    const number = typeof value === 'string' && value.trim() ? Number(value) : value
    return typeof number === 'number' && Number.isFinite(number) ? number : null
}

function objectOf(value: unknown, what: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(what)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function flag(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function optionalText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    return typeof value === 'string' && value ? value : null
}

function unreadable(field: string): DecisionModelProblem {
    return new DecisionModelProblem(`The server’s ${field} could not be read.`)
}
