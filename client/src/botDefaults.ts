// Contract v1 bot defaults: what a new bot of a space starts with, which of those a bot may loosen,
// and the list of bots a save or an "apply to all" would change. A save replaces the whole document,
// so edits are laid over what the server holds now and every other field goes back as it was.

import type { VoiceChoice } from './botDefinition.ts'

/** The settings one default can be applied to every bot for. */
export const botDefaultsSettings = ['model', 'memory', 'voice', 'sandbox', 'limits'] as const
export type BotDefaultsSetting = (typeof botDefaultsSettings)[number]

export type BotDefaultsVoice = { speak: VoiceChoice | null; live: VoiceChoice | null }

export type BotDefaults = {
    /** Set together with `model`, or both null, which leaves the model to whoever makes the bot. */
    modelConnectionId: string | null
    model: string | null
    memoryEnabled: boolean
    /** Each `Changeable` false is a lock: a bot may tighten that default but not loosen it. */
    memoryChangeable: boolean
    /** A null voice, or a null slot, follows the space's voice. */
    voice: BotDefaultsVoice | null
    /** `none`, `private` or `subtree`. */
    sandboxPolicy: string
    /** `off` or `open`. */
    sandboxNetwork: string
    sandboxDesktop: boolean
    sandboxChangeable: boolean
    /** A null limit leaves the space's limit. */
    maxSteps: number | null
    maxTokens: number | null
    maxDelegations: number | null
    limitsChangeable: boolean
}

export type BotDefaultsState = {
    defaults: BotDefaults
    openNetworkAllowed: boolean
    desktopAllowed: boolean
}

/** Only the fields a person changed. A voice edit may carry one slot; a limit may be typed text. */
export type BotDefaultsEdits = Partial<
    Omit<BotDefaults, 'voice' | 'maxSteps' | 'maxTokens' | 'maxDelegations'> & {
        voice: Partial<BotDefaultsVoice> | null
        maxSteps: number | string | null
        maxTokens: number | string | null
        maxDelegations: number | string | null
    }
>

export type BotDefaultsChange = { botId: string; botName: string; now: string; after: string }

export type BotDefaultsPreview = {
    /** One of `botDefaultsSettings`, or `lock` for the bots a save brings down to a locked default. */
    setting: string
    changes: BotDefaultsChange[]
    /** Names exactly this list. Sending it back confirms these changes and no others. */
    fingerprint: string
}

export class BotDefaultsProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'BotDefaultsProblem'
    }
}

/** Another person changed a field this edit also changes. Nothing was sent. */
export class StaleBotDefaults extends Error {
    readonly fields: string[]
    readonly current: BotDefaultsState

    constructor(fields: string[], current: BotDefaultsState) {
        super('Someone else changed these defaults while you were editing. Reload them and try again.')
        this.name = 'StaleBotDefaults'
        this.fields = fields
        this.current = current
    }
}

/** The server changed nothing: these bots would change, and this list has not been confirmed. */
export class BotDefaultsUnconfirmed extends Error {
    readonly preview: BotDefaultsPreview

    constructor(preview: BotDefaultsPreview) {
        super('Nothing was changed. Review the bots this would change and confirm.')
        this.name = 'BotDefaultsUnconfirmed'
        this.preview = preview
    }
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const modelLimit = 200
const wholeLimit = 2_147_483_647

const flags = [
    'memoryEnabled',
    'memoryChangeable',
    'sandboxDesktop',
    'sandboxChangeable',
    'limitsChangeable',
] as const
const limits = [
    ['maxSteps', 1, 'model calls'],
    ['maxTokens', 1, 'tokens'],
    ['maxDelegations', 0, 'handoffs'],
] as const
const editable = new Set<string>([
    'modelConnectionId',
    'model',
    'voice',
    'sandboxPolicy',
    'sandboxNetwork',
    ...flags,
    ...limits.map(([name]) => name),
])

/** Fields that only make sense together, so a change to one by someone else makes an edit of another stale. */
const groups: (keyof BotDefaults)[][] = [
    ['modelConnectionId', 'model'],
    ['sandboxPolicy', 'sandboxNetwork', 'sandboxDesktop'],
    ['memoryEnabled'],
    ['memoryChangeable'],
    ['sandboxChangeable'],
    ['maxSteps'],
    ['maxTokens'],
    ['maxDelegations'],
    ['limitsChangeable'],
]

export function readBotDefaultsState(value: unknown): BotDefaultsState {
    const record = objectOf(value, 'bot defaults')
    return {
        defaults: readBotDefaults(record.defaults),
        openNetworkAllowed: flag(record, 'openNetworkAllowed'),
        desktopAllowed: flag(record, 'desktopAllowed'),
    }
}

export function readBotDefaults(value: unknown): BotDefaults {
    const record = objectOf(value, 'bot defaults')
    return {
        modelConnectionId: optionalText(record, 'modelConnectionId'),
        model: optionalText(record, 'model'),
        memoryEnabled: flag(record, 'memoryEnabled'),
        memoryChangeable: flag(record, 'memoryChangeable'),
        voice: readVoice(record.voice),
        sandboxPolicy: text(record, 'sandboxPolicy'),
        sandboxNetwork: text(record, 'sandboxNetwork'),
        sandboxDesktop: flag(record, 'sandboxDesktop'),
        sandboxChangeable: flag(record, 'sandboxChangeable'),
        maxSteps: whole(record, 'maxSteps'),
        maxTokens: whole(record, 'maxTokens'),
        maxDelegations: whole(record, 'maxDelegations'),
        limitsChangeable: flag(record, 'limitsChangeable'),
    }
}

export function readBotDefaultsPreview(value: unknown, setting: string): BotDefaultsPreview {
    const record = objectOf(value, 'list of changed bots')
    // A list for another setting must never be confirmed as this one.
    if (record.setting !== setting) throw unreadable('list of changed bots')
    const fingerprint = text(record, 'fingerprint')
    if (!fingerprint) throw unreadable('fingerprint')
    return { setting, changes: readBotDefaultsChanges(record.changes), fingerprint }
}

export function readBotDefaultsChanges(value: unknown): BotDefaultsChange[] {
    if (!Array.isArray(value)) throw unreadable('list of changed bots')
    return value.map((item) => {
        const record = objectOf(item, 'list of changed bots')
        return {
            botId: text(record, 'botId'),
            botName: text(record, 'botName'),
            now: text(record, 'now'),
            after: text(record, 'after'),
        }
    })
}

export function settingOf(value: unknown): BotDefaultsSetting {
    const found = botDefaultsSettings.find((name) => name === value)
    if (!found) throw new BotDefaultsProblem('Choose the model, memory, voice, sandbox or limits.')
    return found
}

export function editsOf(value: unknown): BotDefaultsEdits {
    const record = objectOf(value, 'edits', 'The changed defaults could not be read.')
    const names = Object.keys(record)
    if (!names.length) throw new BotDefaultsProblem('Change a default first.')
    // A misspelled or undefined field would otherwise look saved and not be.
    const unknown = names.find((name) => !editable.has(name) || record[name] === undefined)
    if (unknown) throw new BotDefaultsProblem(`The changed ${unknown} could not be read.`)

    const edits: BotDefaultsEdits = {}
    if ('modelConnectionId' in record) {
        edits.modelConnectionId = blank(record.modelConnectionId) ? null : connectionOf(record.modelConnectionId)
    }
    if ('model' in record) edits.model = blank(record.model) ? null : modelOf(record.model, 'Choose a model.')
    for (const name of flags) {
        if (!(name in record)) continue
        const value = record[name]
        if (typeof value !== 'boolean') throw new BotDefaultsProblem(`The changed ${name} could not be read.`)
        edits[name] = value
    }
    if ('sandboxPolicy' in record) {
        edits.sandboxPolicy = oneOf(record.sandboxPolicy, ['none', 'private', 'subtree'], 'Choose who shares the sandbox.')
    }
    if ('sandboxNetwork' in record) {
        edits.sandboxNetwork = oneOf(record.sandboxNetwork, ['off', 'open'], 'Choose whether the sandbox has a network.')
    }
    for (const [name, least, label] of limits) {
        if (name in record) edits[name] = limitOf(record[name], least, label)
    }
    if ('voice' in record) edits.voice = voiceEdit(record.voice)
    return edits
}

/**
 * The complete document to send: the edits over what the server holds now. Throws when the server's
 * value of an edited field is neither what the person started from nor what they chose.
 */
export function mergeBotDefaults(
    state: BotDefaultsState,
    previous: BotDefaults,
    edits: BotDefaultsEdits,
): BotDefaults {
    const seen = overlay(previous, edits)
    const current = state.defaults
    const stale: string[] = []
    for (const group of groups) {
        if (!group.some((name) => name in edits)) continue
        stale.push(...group.filter((name) => current[name] !== previous[name] && current[name] !== seen[name]))
    }
    for (const slot of ['speak', 'live'] as const) {
        if (edits.voice === undefined || (edits.voice !== null && !(slot in edits.voice))) continue
        const held = current.voice?.[slot] ?? null
        const started = previous.voice?.[slot] ?? null
        if (!sameChoice(held, started) && !sameChoice(held, seen.voice?.[slot] ?? null)) stale.push(`voice.${slot}`)
    }
    if (stale.length) throw new StaleBotDefaults(stale, state)

    const next = overlay(current, edits)
    // The server drops half a pair without a word, so it is refused here.
    if ((next.model === null) !== (next.modelConnectionId === null)) {
        throw new BotDefaultsProblem('Choose a model connection and a model together, or neither.')
    }
    return next
}

function overlay(base: BotDefaults, edits: BotDefaultsEdits): BotDefaults {
    const { voice, ...rest } = edits
    // editsOf has already turned typed limits into numbers.
    const next = { ...base, ...(rest as Partial<BotDefaults>) }
    if (voice === undefined) return next
    const slots = voice === null ? { speak: null, live: null } : { speak: null, live: null, ...base.voice, ...voice }
    return { ...next, voice: slots.speak || slots.live ? slots : null }
}

function voiceEdit(value: unknown): Partial<BotDefaultsVoice> | null {
    if (value === null) return null
    const record = objectOf(value, 'voice', 'The changed voice could not be read.')
    const names = Object.keys(record)
    if (!names.length || names.some((name) => (name !== 'speak' && name !== 'live') || record[name] === undefined)) {
        throw new BotDefaultsProblem('The changed voice could not be read.')
    }
    const edit: Partial<BotDefaultsVoice> = {}
    for (const slot of ['speak', 'live'] as const) {
        if (slot in record) edit[slot] = record[slot] === null ? null : choiceEdit(record[slot])
    }
    return edit
}

function choiceEdit(value: unknown): VoiceChoice {
    const record = objectOf(value, 'voice', 'The changed voice could not be read.')
    const voice = record.voice
    if (voice != null && typeof voice !== 'string') throw new BotDefaultsProblem('Choose a voice.')
    return {
        connectionId: connectionOf(record.connectionId),
        model: modelOf(record.model, 'Choose a voice model.'),
        voice: blank(voice) ? null : (voice as string).trim(),
    }
}

function connectionOf(value: unknown): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new BotDefaultsProblem('Choose a model connection of this space.')
    }
    return value.toLowerCase()
}

function modelOf(value: unknown, missing: string): string {
    const model = typeof value === 'string' ? value.trim() : ''
    if (!model) throw new BotDefaultsProblem(missing)
    if (model.length > modelLimit) throw new BotDefaultsProblem(`Keep the model name to ${modelLimit} characters.`)
    return model
}

function limitOf(value: unknown, least: number, label: string): number | null {
    if (blank(value)) return null
    const number = wholeOf(value)
    if (number === null || number < least || number > wholeLimit) {
        throw new BotDefaultsProblem(`Give the limit on ${label} as a whole number of ${least} or more, or leave it empty.`)
    }
    return number
}

function oneOf(value: unknown, choices: string[], missing: string): string {
    if (typeof value !== 'string' || !choices.includes(value)) throw new BotDefaultsProblem(missing)
    return value
}

function sameChoice(left: VoiceChoice | null, right: VoiceChoice | null): boolean {
    if (!left || !right) return left === right
    return left.connectionId === right.connectionId && left.model === right.model && left.voice === right.voice
}

function readVoice(value: unknown): BotDefaultsVoice | null {
    if (value === null || value === undefined) return null
    const record = objectOf(value, 'voice')
    return { speak: readChoice(record.speak), live: readChoice(record.live) }
}

function readChoice(value: unknown): VoiceChoice | null {
    if (value === null || value === undefined) return null
    const record = objectOf(value, 'voice')
    return {
        connectionId: text(record, 'connectionId'),
        model: text(record, 'model'),
        voice: optionalText(record, 'voice'),
    }
}

function blank(value: unknown): boolean {
    return value === null || value === undefined || (typeof value === 'string' && !value.trim())
}

function wholeOf(value: unknown): number | null {
    const number = typeof value === 'string' && /^-?\d+$/.test(value.trim()) ? Number(value) : value
    return typeof number === 'number' && Number.isInteger(number) ? number : null
}

function whole(record: Record<string, unknown>, field: string): number | null {
    if (record[field] === null) return null
    const number = wholeOf(record[field])
    // An unreadable limit must not be saved back as "no limit".
    if (number === null) throw unreadable(field)
    return number
}

function objectOf(value: unknown, what: string, message?: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw message ? new BotDefaultsProblem(message) : unreadable(what)
    }
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function optionalText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    if (value === null || value === undefined) return null
    if (typeof value !== 'string') throw unreadable(field)
    return value || null
}

function flag(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function unreadable(field: string): BotDefaultsProblem {
    return new BotDefaultsProblem(`The server’s ${field} could not be read.`)
}
