// Contract v1 phone connections and cellular voice settings: types, request validators,
// and field-by-field response projection. Every answer is projected field by field and
// rejects secret-like fields so no provider key ever reaches a screen. Nothing here
// persists or logs credentials.

import { DefinitionProblem, type VoiceChoice } from './botDefinition.ts'
import { readVoiceOptions, type VoiceOptions } from './voiceOptions.ts'

/** Server limit for phone provider API keys (backend/drover/voice/phone.py). */
export const phoneKeyMaxLength = 512

export const phoneConnectionStatuses = ['pending', 'ready', 'failed'] as const
export type PhoneConnectionStatus = (typeof phoneConnectionStatuses)[number]

export class PhoneConnectionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'PhoneConnectionProblem'
    }
}

export type PhoneConnectionKind = {
    kind: string
    displayName: string
    keyHint: string
    capabilities: string[]
    tools: string[]
}

export type PhoneConnection = {
    kind: string
    displayName: string
    hasKey: boolean
    status: PhoneConnectionStatus
    testedAt: string | null
    lastError: string | null
    capabilities: string[]
    tools: string[]
}

export type PhoneConnectionsView = {
    connections: PhoneConnection[]
    kinds: PhoneConnectionKind[]
    phoneCallsAllowed: boolean
}

export type PhoneConnectionTest = {
    succeeded: boolean
    failure: string | null
    message: string
    connection: PhoneConnection
}

export type CellularVoiceRequestBody = {
    choice: VoiceChoice | null
}

export type PhoneScopeArgs = {
    account: string
    space: string
}

export type ConnectPhoneConnectionArgs = PhoneScopeArgs & {
    kind: string
    apiKey: string
}

export type DisconnectPhoneConnectionArgs = PhoneScopeArgs & {
    kind: string
}

export type ReplacePhoneConnectionKeyArgs = PhoneScopeArgs & {
    kind: string
    apiKey: string
}

export type TestPhoneConnectionArgs = PhoneScopeArgs & {
    kind: string
}

export type SaveCellularVoiceArgs = PhoneScopeArgs & {
    choice: VoiceChoice | null
}

const maxKindLength = 64
const modelLimit = 200
const voiceLimit = 200
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const whitespaceOrControl = /\s|\p{Cc}/u
const controlPattern = /\p{Cc}/u
const disallowedKindChar = /[/?#%\\]/
const secretField = /(key|secret|token|password|credential|authorization)/i
const statusSet = new Set<string>(phoneConnectionStatuses)

export function phoneKindOf(args: Record<string, unknown>): string {
    const value = args.kind
    if (typeof value !== 'string') throw new PhoneConnectionProblem('Choose a phone provider.')
    const kind = value.trim()
    if (!kind) throw new PhoneConnectionProblem('Choose a phone provider.')
    if (
        kind.length > maxKindLength ||
        kind === '.' ||
        kind === '..' ||
        whitespaceOrControl.test(kind) ||
        disallowedKindChar.test(kind) ||
        hasLoneSurrogate(kind)
    ) {
        throw new PhoneConnectionProblem('That phone provider kind is not valid.')
    }
    return kind
}

/** Validates a phone provider API key without ever including the value in an error message. */
export function phoneApiKeyOf(args: Record<string, unknown>): string {
    const raw = args.apiKey
    if (typeof raw !== 'string') throw new PhoneConnectionProblem('Paste a phone provider API key.')
    const key = raw.trim()
    if (!key) throw new PhoneConnectionProblem('Paste a phone provider API key.')
    if (key.length > phoneKeyMaxLength || whitespaceOrControl.test(key) || hasLoneSurrogate(key)) {
        throw new PhoneConnectionProblem('Paste the key without spaces or line breaks.')
    }
    return key
}

export function connectPhoneConnectionBodyOf(args: Record<string, unknown>): {
    kind: string
    apiKey: string
} {
    return {
        kind: phoneKindOf(args),
        apiKey: phoneApiKeyOf(args),
    }
}

export function replacePhoneKeyBodyOf(args: Record<string, unknown>): { apiKey: string } {
    return { apiKey: phoneApiKeyOf(args) }
}

export function cellularVoiceBodyOf(args: Record<string, unknown>): CellularVoiceRequestBody {
    if (!('choice' in args) || args.choice === undefined) {
        if (
            ('connectionId' in args && args.connectionId !== undefined) ||
            ('model' in args && args.model !== undefined) ||
            ('voice' in args && args.voice !== undefined)
        ) {
            throw new PhoneConnectionProblem("Pass the cellular voice setting under 'choice'.")
        }
        throw new PhoneConnectionProblem('Choose a cellular voice model, or pass null for automatic.')
    }
    if (args.choice === null) return { choice: null }
    const record = objectOf(
        args.choice,
        'cellular voice choice',
        'Choose a cellular voice model, or leave it on automatic.',
    )
    const connectionId = connectionIdOf(record.connectionId)
    const model = modelOf(record.model)
    const voice = voiceOf(record.voice)
    return { choice: { connectionId, model, voice } }
}

export function readPhoneConnectionsView(value: unknown): PhoneConnectionsView {
    const record = objectOf(value, 'phone connections')
    rejectSecretFields(record, 'phone connections')
    if (!Array.isArray(record.connections)) throw unreadable('phone connections')
    if (!Array.isArray(record.kinds)) throw unreadable('phone provider kinds')
    return {
        connections: record.connections.map((item) => readPhoneConnection(item)),
        kinds: record.kinds.map((item) => readPhoneConnectionKind(item)),
        phoneCallsAllowed: flag(record, 'phoneCallsAllowed', 'phone connections'),
    }
}

export function readPhoneConnection(value: unknown): PhoneConnection {
    const record = objectOf(value, 'phone connection')
    rejectSecretFields(record, 'phone connection', allowedConnectionKeyFields)
    const status = requiredText(record, 'status', 'phone connection')
    if (!statusSet.has(status)) throw unreadable('phone connection status')
    return {
        kind: requiredText(record, 'kind', 'phone connection'),
        displayName: requiredText(record, 'displayName', 'phone connection'),
        hasKey: flag(record, 'hasKey', 'phone connection'),
        status: status as PhoneConnectionStatus,
        testedAt: nullableNonEmptyText(record, 'testedAt', 'phone connection'),
        lastError: nullableText(record, 'lastError', 'phone connection'),
        capabilities: textArray(record, 'capabilities', 'phone connection'),
        tools: textArray(record, 'tools', 'phone connection'),
    }
}

export function readPhoneConnectionTest(value: unknown): PhoneConnectionTest {
    const record = objectOf(value, 'phone connection test')
    rejectSecretFields(record, 'phone connection test')
    const succeeded = flag(record, 'succeeded', 'phone connection test')
    const failure = nullableNonEmptyText(record, 'failure', 'phone connection test')
    if (succeeded && failure !== null) throw unreadable('phone connection test')
    return {
        succeeded,
        failure,
        message: text(record, 'message', 'phone connection test'),
        connection: readPhoneConnection(record.connection),
    }
}

export function readCellularVoiceOptions(value: unknown): VoiceOptions {
    const record = objectOf(value, 'voice options')
    rejectSecretFieldsDeep(record, 'voice options')
    try {
        return readVoiceOptions(record)
    } catch (error) {
        if (error instanceof DefinitionProblem) throw new PhoneConnectionProblem(error.message)
        throw error
    }
}

const allowedConnectionKeyFields = new Set<string>(['hasKey'])
const allowedKindKeyFields = new Set<string>(['keyHint'])

function readPhoneConnectionKind(value: unknown): PhoneConnectionKind {
    const record = objectOf(value, 'phone provider kind')
    rejectSecretFields(record, 'phone provider kind', allowedKindKeyFields)
    return {
        kind: requiredText(record, 'kind', 'phone provider kind'),
        displayName: requiredText(record, 'displayName', 'phone provider kind'),
        keyHint: text(record, 'keyHint', 'phone provider kind'),
        capabilities: textArray(record, 'capabilities', 'phone provider kind'),
        tools: textArray(record, 'tools', 'phone provider kind'),
    }
}

function connectionIdOf(value: unknown): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new PhoneConnectionProblem(
            'Choose a model connection of this space, or leave cellular voice on automatic.',
        )
    }
    return value.toLowerCase()
}

function modelOf(value: unknown): string {
    if (typeof value !== 'string') throw new PhoneConnectionProblem('Name the model.')
    const model = value.trim()
    if (!model || model.length > modelLimit || controlPattern.test(model) || hasLoneSurrogate(model)) {
        throw new PhoneConnectionProblem('Name the model.')
    }
    return model
}

function voiceOf(value: unknown): string | null {
    if (value === undefined || value === null || value === '') return null
    if (typeof value !== 'string') throw new PhoneConnectionProblem('Name a valid voice.')
    if (value.length > voiceLimit || controlPattern.test(value) || hasLoneSurrogate(value)) {
        throw new PhoneConnectionProblem('Name a valid voice.')
    }
    const voice = value.trim()
    return voice || null
}

function rejectSecretFields(
    record: Record<string, unknown>,
    field: string,
    allowed: ReadonlySet<string> = emptyAllowed,
) {
    for (const name of Object.keys(record)) {
        if (!allowed.has(name) && secretField.test(name)) {
            throw unreadable(field)
        }
    }
}

function rejectSecretFieldsDeep(value: unknown, field: string) {
    if (!value || typeof value !== 'object') return
    if (Array.isArray(value)) {
        for (const item of value) rejectSecretFieldsDeep(item, field)
        return
    }
    const record = value as Record<string, unknown>
    rejectSecretFields(record, field)
    for (const child of Object.values(record)) rejectSecretFieldsDeep(child, field)
}

const emptyAllowed = new Set<string>()

function objectOf(value: unknown, what: string, message?: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw message ? new PhoneConnectionProblem(message) : unreadable(what)
    }
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, name: string, what: string): string {
    const value = record[name]
    if (typeof value !== 'string') throw unreadable(`${what} ${name}`)
    return value
}

function requiredText(record: Record<string, unknown>, name: string, what: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value.trim()) throw unreadable(`${what} ${name}`)
    return value
}

function nullableText(record: Record<string, unknown>, name: string, what: string): string | null {
    const value = record[name]
    if (value === null) return null
    if (typeof value !== 'string') throw unreadable(`${what} ${name}`)
    return value || null
}

function nullableNonEmptyText(record: Record<string, unknown>, name: string, what: string): string | null {
    const value = record[name]
    if (value === null) return null
    if (typeof value !== 'string' || !value.trim()) throw unreadable(`${what} ${name}`)
    return value
}

function flag(record: Record<string, unknown>, name: string, what: string): boolean {
    const value = record[name]
    if (typeof value !== 'boolean') throw unreadable(`${what} ${name}`)
    return value
}

function textArray(record: Record<string, unknown>, name: string, what: string): string[] {
    const value = record[name]
    if (!Array.isArray(value)) throw unreadable(`${what} ${name}`)
    const out: string[] = []
    for (const item of value) {
        if (typeof item !== 'string' || !item.trim()) throw unreadable(`${what} ${name}`)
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

function unreadable(field: string): PhoneConnectionProblem {
    return new PhoneConnectionProblem(`The server’s ${field} could not be read.`)
}
