// Contract v1 space voice options, projected for the read-only Preferences Voice panel.
// Members read the space slots. This mapping does not write space settings or a bot's own voice.

import { DefinitionProblem } from './botDefinition.ts'

export type VoiceSource = {
    connectionId: string | null
    connectionName: string
    model: string
    isServer: boolean
    isPrivateAddress: boolean
    allowCustomVoice: boolean
}

export type VoiceSelected = {
    connectionId: string | null
    connectionName: string
    model: string
    voice?: string
    automatic: boolean
    isServer: boolean
    isPrivateAddress: boolean
}

export type VoiceSlot = {
    sources: VoiceSource[]
    selected?: VoiceSelected
}

export type VoiceLimits = {
    maxRecordingBytes?: number
    maxReadAloudCharacters?: number
    maxCallMinutes?: number
}

export type VoiceOptions = {
    listen: VoiceSlot
    speak: VoiceSlot
    live: VoiceSlot
    cellular?: VoiceSlot
    limits: VoiceLimits
}

export function readVoiceOptions(value: unknown): VoiceOptions {
    const record = objectOf(value, 'voice options')
    const options: VoiceOptions = {
        listen: readSlot(record.listen, 'listen'),
        speak: readSlot(record.speak, 'speak'),
        live: readSlot(record.live, 'live'),
        limits: readLimits(record.limits),
    }
    if (record.cellular != null) options.cellular = readSlot(record.cellular, 'cellular')
    return options
}

function readSlot(value: unknown, field: string): VoiceSlot {
    const record = objectOf(value, field)
    if (!Array.isArray(record.sources)) throw unreadable(`${field} sources`)
    const slot: VoiceSlot = { sources: record.sources.map((item) => readSource(item, field)) }
    if (record.selected != null) slot.selected = readSelected(record.selected, field)
    return slot
}

function readSource(value: unknown, field: string): VoiceSource {
    const record = objectOf(value, `${field} source`)
    return {
        connectionId: optionalId(record.connectionId, `${field} connectionId`),
        connectionName: typeof record.connectionName === 'string' ? record.connectionName : missing(`${field} connectionName`),
        model: text(record, 'model', field),
        isServer: bool(record, 'isServer', field),
        isPrivateAddress: bool(record, 'isPrivateAddress', field),
        allowCustomVoice: record.allowCustomVoice === true,
    }
}

function readSelected(value: unknown, field: string): VoiceSelected {
    const record = objectOf(value, `${field} selected`)
    const selected: VoiceSelected = {
        connectionId: optionalId(record.connectionId, `${field} connectionId`),
        connectionName: typeof record.connectionName === 'string' ? record.connectionName : missing(`${field} connectionName`),
        model: text(record, 'model', field),
        automatic: bool(record, 'automatic', field),
        isServer: bool(record, 'isServer', field),
        isPrivateAddress: bool(record, 'isPrivateAddress', field),
    }
    if (typeof record.voice === 'string' && record.voice) selected.voice = record.voice
    else if (record.voice != null && typeof record.voice !== 'string') throw unreadable(`${field} voice`)
    return selected
}

function readLimits(value: unknown): VoiceLimits {
    const record = objectOf(value, 'limits')
    const limits: VoiceLimits = {}
    const recording = whole(record.maxRecordingBytes)
    const aloud = whole(record.maxReadAloudCharacters)
    const minutes = whole(record.maxCallMinutes)
    if (recording != null) limits.maxRecordingBytes = recording
    if (aloud != null) limits.maxReadAloudCharacters = aloud
    if (minutes != null) limits.maxCallMinutes = minutes
    return limits
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, name: string, field: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw unreadable(`${field} ${name}`)
    return value
}

function bool(record: Record<string, unknown>, name: string, field: string): boolean {
    const value = record[name]
    if (typeof value !== 'boolean') throw unreadable(`${field} ${name}`)
    return value
}

function optionalId(value: unknown, field: string): string | null {
    if (value == null || value === '') return null
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function whole(value: unknown): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number' && Number.isInteger(value)) return value
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    throw unreadable('limits')
}

function missing(field: string): never {
    throw unreadable(field)
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
