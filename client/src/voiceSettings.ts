// Contract v1 space voice settings, bounded live voice sample contract, and avatar service settings.
// PUT /voice/settings replaces listen, speak and live together, so edits merge over a fresh read
// and refuse stale writes before sending. Avatar API keys are validated without echoing their value
// and never appear in any returned shape.

import { DefinitionProblem, type VoiceChoice } from './botDefinition.ts'
import { readVoiceOptions, type VoiceOptions, type VoiceSlot } from './voiceOptions.ts'

export const voiceSlotNames = ['listen', 'speak', 'live'] as const
export type VoiceSlotName = (typeof voiceSlotNames)[number]

/** Server bound for POST /voice/live-sample: up to 8 seconds of 24 kHz 16-bit mono PCM. */
export const liveSampleRateHz = 24_000
export const liveSampleChannels = 1
export const liveSampleBitsPerSample = 16
export const liveSampleMaxSeconds = 8
export const liveSampleMaxBytes = liveSampleRateHz * (liveSampleBitsPerSample / 8) * liveSampleMaxSeconds

/** Server limit for Simli and Talking Avatar API keys (backend/drover/voice/avatars.py). */
export const avatarKeyMaxLength = 1_024

export type VoiceSettings = {
    listen: VoiceChoice | null
    speak: VoiceChoice | null
    live: VoiceChoice | null
}

/** Only the slots a person changed. A null slot returns that slot to automatic server choice. */
export type VoiceSettingsEdits = Partial<VoiceSettings>

export type LiveVoiceSample = {
    contentType: 'audio/pcm'
    sampleRateHz: typeof liveSampleRateHz
    channels: typeof liveSampleChannels
    bitsPerSample: typeof liveSampleBitsPerSample
    audio: Uint8Array
}

export type AvatarServiceProvider = 'simli' | 'talkingAvatar'

export type AvatarServiceSettings = {
    available: boolean
    connected: boolean
}

export class VoiceSettingsProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'VoiceSettingsProblem'
    }
}

/** Another admin changed a voice slot this edit also changes. Nothing was written. */
export class StaleVoiceSettings extends Error {
    readonly fields: VoiceSlotName[]
    readonly current: VoiceOptions

    constructor(fields: VoiceSlotName[], current: VoiceOptions) {
        super('Someone else changed these voice settings while you were editing. Reload them and try again.')
        this.name = 'StaleVoiceSettings'
        this.fields = fields
        this.current = current
    }
}

/** Another admin or server setting changed this avatar service before the write. Nothing was written. */
export class StaleAvatarSettings extends Error {
    readonly provider: AvatarServiceProvider
    readonly current: AvatarServiceSettings

    constructor(provider: AvatarServiceProvider, current: AvatarServiceSettings) {
        const label = providerLabel(provider)
        super(`${label} settings changed while you were editing. Reload them and try again.`)
        this.name = 'StaleAvatarSettings'
        this.provider = provider
        this.current = current
    }
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const modelLimit = 200
const voiceLimit = 200
const controlChar = /[\u0000-\u001f\u007f-\u009f]/
const printableAscii = /^[\x21-\x7e]+$/
const secretField = /(key|secret|token|password|credential|authorization)/i
const slotSet = new Set<string>(voiceSlotNames)

export function readSpaceVoiceOptions(value: unknown): VoiceOptions {
    const record = objectOf(value, 'voice options')
    rejectSecretFields(record, 'voice options')
    try {
        return readVoiceOptions(record)
    } catch (error) {
        if (error instanceof DefinitionProblem) throw new VoiceSettingsProblem(error.message)
        throw error
    }
}

/** Extracts the space's explicit per-slot choices from VoiceOptions; automatic or server slots read as null. */
export function voiceSettingsOf(options: VoiceOptions): VoiceSettings {
    return {
        listen: slotChoice(options.listen),
        speak: slotChoice(options.speak),
        live: slotChoice(options.live),
    }
}

export function previousVoiceSettingsOf(value: unknown): VoiceSettings {
    if (value === undefined || value === null) {
        throw new VoiceSettingsProblem('Load the voice settings before changing them.')
    }
    const record = objectOf(value, 'previous voice settings', 'The previous voice settings could not be read.')
    for (const slot of voiceSlotNames) {
        if (!(slot in record) || record[slot] === undefined) {
            throw new VoiceSettingsProblem('The previous voice settings could not be read.')
        }
    }
    return {
        listen: choiceOf(record.listen, 'listen'),
        speak: choiceOf(record.speak, 'speak'),
        live: choiceOf(record.live, 'live'),
    }
}

export function voiceSettingsEditsOf(value: unknown): VoiceSettingsEdits {
    const record = objectOf(value, 'edits', 'The changed voice settings could not be read.')
    const names = Object.keys(record)
    if (!names.length) throw new VoiceSettingsProblem('Change a voice setting first.')
    const unknown = names.find((name) => !slotSet.has(name) || record[name] === undefined)
    if (unknown) throw new VoiceSettingsProblem(`The changed ${unknown} setting could not be read.`)
    const edits: VoiceSettingsEdits = {}
    for (const slot of voiceSlotNames) {
        if (slot in record) edits[slot] = choiceOf(record[slot], slot)
    }
    return edits
}

/**
 * Merges edited slots over the server's current voice settings.
 * Throws StaleVoiceSettings when another admin changed an edited slot to a different value.
 */
export function mergeVoiceSettings(
    currentOptions: VoiceOptions,
    previous: VoiceSettings,
    edits: VoiceSettingsEdits,
): VoiceSettings {
    const current = voiceSettingsOf(currentOptions)
    const stale: VoiceSlotName[] = []
    for (const slot of voiceSlotNames) {
        if (!(slot in edits)) continue
        const nextChoice = edits[slot] ?? null
        if (!sameChoice(current[slot], previous[slot]) && !sameChoice(current[slot], nextChoice)) {
            stale.push(slot)
        }
    }
    if (stale.length) throw new StaleVoiceSettings(stale, currentOptions)
    return {
        listen: 'listen' in edits ? (edits.listen ?? null) : current.listen,
        speak: 'speak' in edits ? (edits.speak ?? null) : current.speak,
        live: 'live' in edits ? (edits.live ?? null) : current.live,
    }
}

export function liveSampleChoiceOf(args: Record<string, unknown>): VoiceChoice | null {
    if (!('choice' in args) || args.choice === undefined || args.choice === null) {
        if (
            ('connectionId' in args && args.connectionId !== undefined) ||
            ('model' in args && args.model !== undefined) ||
            ('voice' in args && args.voice !== undefined)
        ) {
            throw new VoiceSettingsProblem("Pass the live model under 'choice'.")
        }
        return null
    }
    const choice = choiceOf(args.choice, 'live')
    if (!choice) throw new VoiceSettingsProblem('Choose a live model connection and model, or omit choice.')
    return choice
}

export function readAvatarSettings(value: unknown, provider: AvatarServiceProvider): AvatarServiceSettings {
    const label = providerLabel(provider)
    const record = objectOf(value, `${label} settings`)
    rejectSecretFields(record, `${label} settings`)
    if (typeof record.available !== 'boolean' || typeof record.connected !== 'boolean') {
        throw unreadable(`${label} settings`)
    }
    return {
        available: record.available,
        connected: record.connected,
    }
}

export function previousAvatarSettingsOf(
    value: unknown,
    provider: AvatarServiceProvider,
): AvatarServiceSettings | null {
    if (value === undefined || value === null) return null
    const label = providerLabel(provider)
    const record = objectOf(value, `previous ${label} settings`, `The previous ${label} settings could not be read.`)
    if (typeof record.available !== 'boolean' || typeof record.connected !== 'boolean') {
        throw new VoiceSettingsProblem(`The previous ${label} settings could not be read.`)
    }
    return {
        available: record.available,
        connected: record.connected,
    }
}

/** Validates an avatar provider API key without ever including the value in an error message. */
export function avatarKeyOf(value: unknown, provider: AvatarServiceProvider): string {
    const label = providerLabel(provider)
    if (typeof value !== 'string') throw new VoiceSettingsProblem(`Paste a ${label} API key.`)
    const key = value.trim()
    if (!key) throw new VoiceSettingsProblem(`Paste a ${label} API key.`)
    if (key.length > avatarKeyMaxLength || !printableAscii.test(key)) {
        throw new VoiceSettingsProblem(`Paste a ${label} API key without spaces or line breaks.`)
    }
    return key
}

export function providerLabel(provider: AvatarServiceProvider): string {
    return provider === 'simli' ? 'Simli' : 'Talking Avatar'
}

export function slotChoice(slot: VoiceSlot): VoiceChoice | null {
    const selected = slot.selected
    if (!selected || selected.automatic || selected.isServer || !selected.connectionId) return null
    return {
        connectionId: selected.connectionId.toLowerCase(),
        model: selected.model,
        voice: selected.voice ?? null,
    }
}

function choiceOf(value: unknown, slot: VoiceSlotName): VoiceChoice | null {
    if (value === null) return null
    const record = objectOf(value, `${slot} voice`, `Choose a ${slot} model, or leave it on automatic.`)
    const connectionId = connectionOf(record.connectionId)
    const model = modelOf(record.model)
    const voice = voiceOf(record.voice)
    return { connectionId, model, voice }
}

function connectionOf(value: unknown): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new VoiceSettingsProblem('Choose a model connection of this space, or leave the slot on automatic.')
    }
    return value.toLowerCase()
}

function modelOf(value: unknown): string {
    if (typeof value !== 'string') throw new VoiceSettingsProblem('Name the model.')
    const model = value.trim()
    if (!model || model.length > modelLimit || hasLoneSurrogate(model)) {
        throw new VoiceSettingsProblem('Name the model.')
    }
    return model
}

function voiceOf(value: unknown): string | null {
    if (value === undefined || value === null || value === '') return null
    if (typeof value !== 'string') throw new VoiceSettingsProblem('Name a valid voice.')
    if (value.length > voiceLimit || controlChar.test(value) || hasLoneSurrogate(value)) {
        throw new VoiceSettingsProblem('Name a valid voice.')
    }
    const voice = value.trim()
    return voice || null
}

export function sameChoice(left: VoiceChoice | null, right: VoiceChoice | null): boolean {
    if (!left || !right) return left === right
    return (
        left.connectionId.toLowerCase() === right.connectionId.toLowerCase() &&
        left.model === right.model &&
        (left.voice ?? null) === (right.voice ?? null)
    )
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

function rejectSecretFields(record: Record<string, unknown>, field: string) {
    if (Object.keys(record).some((name) => secretField.test(name))) {
        throw unreadable(field)
    }
}

function objectOf(value: unknown, what: string, message?: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw message ? new VoiceSettingsProblem(message) : unreadable(what)
    }
    return value as Record<string, unknown>
}

function unreadable(field: string): VoiceSettingsProblem {
    return new VoiceSettingsProblem(`The server’s ${field} could not be read.`)
}
