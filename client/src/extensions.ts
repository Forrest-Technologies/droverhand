// Contract v1 extensions: types, strict inert input validation, request body builders,
// and field-by-field response projection for ListExtensions, PreviewExtension,
// ImportExtension, ConnectExtension, and RemoveExtension.
//
// Untrusted extension files remain inert data: nothing here executes, evaluates,
// fetches remote URLs, interpolates templates, or applies themes/rules/grants.
// Secret settings and header values never appear in projections or error messages.

import { isUuid, maxAttachmentNameLength } from './attachmentBounds.ts'
import type { BotRuleBody, RuleCondition } from './botRules.ts'
import { encodeUtf8, utf8ByteLength } from './botTransfer.ts'

/** Server bounds from backend/drover/extensions/package.py and docs/architecture/17-extensions.md. */
export const extensionFileVersion = 2
export const extensionFileMaxBytes = 256 * 1024
export const extensionMaxNestingDepth = 16
export const extensionMaxSettings = 20
export const extensionMaxContents = 49
export const extensionMaxThemes = 8
export const extensionMaxRules = 20
export const extensionMaxSkills = 20
export const extensionMaxSuggestedTools = 50
export const extensionMaxChoices = 50
export const extensionMaxNameLength = 200
export const extensionMaxDescriptionLength = 2000
export const extensionMaxSettingLabelLength = 100
export const extensionMaxSettingHelpLength = 500
export const extensionMaxChoiceLength = 100
export const extensionMaxToolWhyLength = 500
export const extensionSettingValueMaxLength = 200
export const extensionSecretMaxLength = 4096

export const extensionSettingTypes = ['text', 'number', 'choice', 'toggle', 'secret'] as const
export type ExtensionSettingType = (typeof extensionSettingTypes)[number]

export const extensionAuthKinds = ['none', 'header', 'oauth'] as const
export type ExtensionAuthKind = (typeof extensionAuthKinds)[number]

export const extensionConnectionStatuses = ['pending', 'ready', 'failed', 'disabled'] as const
export type ExtensionConnectionStatus = (typeof extensionConnectionStatuses)[number]

export class ExtensionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ExtensionProblem'
    }
}

export type ExtensionSetting = {
    key: string
    label: string
    type: ExtensionSettingType
    help: string
    choices: string[]
    default: string | null
}

export type ExtensionThemeSummary = {
    id: string
    name: string
    intent: string
}

export type ExtensionParts = {
    settings: ExtensionSetting[]
    themes: ExtensionThemeSummary[]
    rules: BotRuleBody[]
    /** Their order numbers them for a review. */
    skills: ExtensionSkill[]
}

export type ExtensionSkill = { name: string; description: string }

export type ExtensionSuggestedTool = {
    name: string
    why: string
}

export type ExtensionToolStatus = {
    name: string
    why: string
    toolId: string | null
}

export type ExtensionConnectionPreview = {
    name: string
    url: string
    host: string
    auth: ExtensionAuthKind
    headerName: string | null
    isLocal: boolean
    available: boolean
    dependsOnSettings: boolean
    asksForHeader: boolean
    suggestedTools: ExtensionSuggestedTool[]
}

export type ExtensionConnectionSummary = {
    name: string
    url: string
    host: string
    auth: ExtensionAuthKind
    headerName: string | null
    isLocal: boolean
    available: boolean
    dependsOnSettings: boolean
    asksForHeader: boolean
    connectionId: string | null
    status: ExtensionConnectionStatus | null
    problem: string | null
    tools: ExtensionToolStatus[]
}

export type ExtensionPreview = {
    reviewId: string
    packageId: string
    name: string
    description: string
    alreadyInstalled: boolean
    canImport: boolean
    connection: ExtensionConnectionPreview | null
    parts: ExtensionParts
    fileName?: string
}

export type ExtensionSummary = {
    id: string
    packageId: string
    name: string
    description: string
    installedAt: string
    connection: ExtensionConnectionSummary | null
    filledSettings: Record<string, string>
    parts: ExtensionParts
}

export type ConnectExtensionRequestBody = {
    acceptLocalAddress: boolean
    headerValue?: string | null
    settings?: Record<string, string> | null
}

export type ExtensionScopeArgs = {
    account: string
    space: string
}

export type PreviewExtensionArgs = ExtensionScopeArgs & {
    signal?: AbortSignal
    package?: string
    source?: 'text' | 'file'
    handle?: unknown
    ticket?: number
}

export type ImportExtensionArgs = ExtensionScopeArgs & {
    reviewId: string
    confirmed: boolean
    package?: string
}

export type ConnectExtensionArgs = ExtensionScopeArgs & {
    extension?: string
    extensionId?: string
    acceptLocalAddress?: boolean
    headerValue?: string | null
    settings?: Record<string, string> | null
}

export type RemoveExtensionArgs = ExtensionScopeArgs & {
    extension?: string
    extensionId?: string
}

const emptyUuid = '00000000-0000-0000-0000-000000000000'
const packageIdPattern = /^[a-z0-9][a-z0-9.-]{2,99}$/
const settingKeyPattern = /^[a-z][a-z0-9-]{0,39}$/
const settingTypeSet = new Set<string>(extensionSettingTypes)
const authKindSet = new Set<string>(extensionAuthKinds)
const statusSet = new Set<string>(extensionConnectionStatuses)
const ruleCheckpoints = new Set<string>(['before_tool', 'after_tool', 'before_reply', 'message_arrives'])
const ruleEffects = new Set<string>(['redact', 'ask', 'block', 'stop'])
const forbiddenPrototypeKeys = new Set<string>(['__proto__', 'constructor', 'prototype'])
const secretField = /(key|secret|token|password|credential|authorization|headervalue|headertemplate)/i
const allowedSettingSecretFields = new Set<string>(['key'])
const emptyAllowed = new Set<string>()

const allowedPackageKeys = new Set<string>(['version', 'id', 'name', 'description', 'settings', 'contents'])
const allowedSettingKeys = new Set<string>(['key', 'label', 'type', 'help', 'choices', 'default'])
const allowedRecipeKeys = new Set<string>([
    'kind',
    'name',
    'url',
    'auth',
    'headerName',
    'headerTemplate',
    'suggestedTools',
])
const allowedSuggestedKeys = new Set<string>(['name', 'why'])
const allowedThemePartKeys = new Set<string>(['kind', 'theme'])
const allowedRulePartKeys = new Set<string>(['kind', 'name', 'checkpoint', 'effect', 'conditions'])
const allowedSkillPartKeys = new Set<string>(['kind', 'document'])

export { encodeUtf8, utf8ByteLength }

export function extensionIdOf(args: Record<string, unknown>): string {
    const hasExtension = args.extension !== undefined && args.extension !== null && args.extension !== ''
    const hasExtensionId = args.extensionId !== undefined && args.extensionId !== null && args.extensionId !== ''
    if (hasExtension && hasExtensionId && args.extension !== args.extensionId) {
        throw new ExtensionProblem('Choose a single extension of this space.')
    }
    const raw = hasExtension ? args.extension : args.extensionId
    if (!isNonZeroUuid(raw)) {
        throw new ExtensionProblem('Choose an extension of this space.')
    }
    return raw.toLowerCase()
}

/** Strict UTF-8 decoding for picked extension files. Binary or invalid byte sequences fail closed. */
export function decodeExtensionFileBytes(bytes: Uint8Array): string {
    if (bytes.byteLength > extensionFileMaxBytes) {
        throw new ExtensionProblem('This file is larger than an extension file can be (256 KB).')
    }
    const ctor = (
        globalThis as {
            TextDecoder?: new (label?: string, options?: { fatal?: boolean }) => {
                decode(input?: Uint8Array): string
            }
        }
    ).TextDecoder
    if (ctor) {
        try {
            return new ctor('utf-8', { fatal: true }).decode(bytes)
        } catch {
            throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
        }
    }
    return decodeUtf8Strict(bytes)
}

/**
 * Validates raw extension file text locally before sending it to the server.
 * Refuses oversized payloads, non-JSON, bot files, unknown keys/kinds, excessive nesting,
 * secret defaults, NUL bytes, and lone surrogates while returning the exact original string
 * so server review and import operate on identical bytes.
 */
export function validateExtensionText(raw: unknown): string {
    if (typeof raw !== 'string' || !raw.trim()) {
        throw new ExtensionProblem('Choose an extension file or paste its text first.')
    }
    if (utf8ByteLength(raw) > extensionFileMaxBytes) {
        throw new ExtensionProblem('This file is larger than an extension file can be (256 KB).')
    }
    if (raw.includes('\0') || hasLoneSurrogate(raw)) {
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
    let parsed: unknown
    try {
        parsed = JSON.parse(raw) as unknown
    } catch {
        throw new ExtensionProblem('Choose a valid DroverHand extension file.')
    }
    if (!isPlainObject(parsed)) {
        throw new ExtensionProblem('Choose a valid DroverHand extension file.')
    }
    assertSafeTree(parsed, 1)
    if (looksLikeBotFile(parsed)) {
        throw new ExtensionProblem('This looks like a bot file, not an extension file.')
    }
    validatePackageObject(parsed)
    return raw
}

/** Sanitizes a host-picked filename for preview display without exposing paths or control characters. */
export function safeExtensionFileName(name: string): string | undefined {
    const base = name.replace(/\\/g, '/').split('/').pop() ?? ''
    const cleaned = base.replace(/[\0-\x1f\x7f]/g, '').trim()
    if (!cleaned || cleaned === '.' || cleaned === '..' || cleaned.includes('..')) return undefined
    if (cleaned.length > maxAttachmentNameLength) return cleaned.slice(0, maxAttachmentNameLength)
    return cleaned
}

/**
 * Validates and builds a ConnectExtensionRequest body without ever including a secret
 * setting or header value in an error message.
 */
export function connectExtensionBodyOf(args: Record<string, unknown>): ConnectExtensionRequestBody {
    if ('url' in args && args.url !== undefined && args.url !== null) {
        throw new ExtensionProblem('The tool server address comes from the extension file.')
    }
    const acceptLocal = args.acceptLocalAddress === undefined ? false : args.acceptLocalAddress
    if (typeof acceptLocal !== 'boolean') {
        throw new ExtensionProblem('Choose whether to allow a local or non-HTTPS address.')
    }
    const body: ConnectExtensionRequestBody = {
        acceptLocalAddress: acceptLocal,
    }
    if (args.headerValue !== undefined) {
        if (args.headerValue === null) {
            body.headerValue = null
        } else {
            if (
                typeof args.headerValue !== 'string' ||
                !args.headerValue.trim() ||
                args.headerValue.length > extensionSecretMaxLength ||
                hasAsciiControl(args.headerValue) ||
                hasLoneSurrogate(args.headerValue)
            ) {
                throw new ExtensionProblem('Enter a valid header value without control characters.')
            }
            body.headerValue = args.headerValue
        }
    }
    if (args.settings !== undefined) {
        if (args.settings === null) {
            body.settings = null
        } else {
            if (!isPlainObject(args.settings)) {
                throw new ExtensionProblem('Check the extension setting values.')
            }
            const entries = Object.entries(args.settings)
            if (entries.length > extensionMaxSettings) {
                throw new ExtensionProblem('Too many extension settings were provided.')
            }
            const clean: Record<string, string> = {}
            for (const [key, value] of entries) {
                if (forbiddenPrototypeKeys.has(key) || !settingKeyPattern.test(key)) {
                    throw new ExtensionProblem('Check the extension setting names.')
                }
                if (
                    typeof value !== 'string' ||
                    !value.trim() ||
                    value.length > extensionSecretMaxLength ||
                    hasAsciiControl(value) ||
                    hasLoneSurrogate(value)
                ) {
                    throw new ExtensionProblem('Check the extension setting values without control characters.')
                }
                clean[key] = value
            }
            body.settings = clean
        }
    }
    return body
}

export function readExtensionList(value: unknown): ExtensionSummary[] {
    if (!Array.isArray(value)) throw unreadable('extensions')
    return value.map((item) => readExtensionSummary(item))
}

export function readExtensionSummary(value: unknown): ExtensionSummary {
    const record = objectOf(value, 'extension')
    rejectSecretFields(record, 'extension')
    const id = requireUuid(record.id, 'extension id')
    const packageId = requiredText(record, 'packageId', 'extension')
    const name = requiredText(record, 'name', 'extension')
    const description = text(record, 'description', 'extension')
    const installedAt = requiredText(record, 'installedAt', 'extension')
    const parts = record.parts === undefined ? emptyParts() : readExtensionParts(record.parts)
    const filledSettings =
        record.filledSettings === undefined ? {} : readFilledSettings(record.filledSettings, parts.settings)
    const connection =
        record.connection === undefined || record.connection === null
            ? null
            : readExtensionConnectionSummary(record.connection)
    return {
        id,
        packageId,
        name,
        description,
        installedAt,
        connection,
        filledSettings,
        parts,
    }
}

export function readExtensionPreview(
    value: unknown,
    reviewId: string,
    fileName?: string,
): ExtensionPreview {
    const record = objectOf(value, 'extension preview')
    rejectSecretFields(record, 'extension preview')
    const packageId = requiredText(record, 'packageId', 'extension preview')
    const name = requiredText(record, 'name', 'extension preview')
    const description = text(record, 'description', 'extension preview')
    const alreadyInstalled = flag(record, 'alreadyInstalled', 'extension preview')
    const parts = record.parts === undefined ? emptyParts() : readExtensionParts(record.parts)
    const connection =
        record.connection === undefined || record.connection === null
            ? null
            : readExtensionConnectionPreview(record.connection)
    const preview: ExtensionPreview = {
        reviewId,
        packageId,
        name,
        description,
        alreadyInstalled,
        canImport: !alreadyInstalled,
        connection,
        parts,
    }
    if (fileName) preview.fileName = fileName
    return preview
}

export function readExtensionParts(value: unknown): ExtensionParts {
    const record = objectOf(value, 'extension parts')
    rejectSecretFields(record, 'extension parts')
    const settings =
        record.settings === undefined
            ? []
            : arrayOf(record.settings, 'extension settings').map((item) => readExtensionSetting(item))
    const themes =
        record.themes === undefined
            ? []
            : arrayOf(record.themes, 'extension themes').map((item) => readExtensionThemeSummary(item))
    const rules =
        record.rules === undefined
            ? []
            : arrayOf(record.rules, 'extension rules').map((item) => readExtensionRule(item))
    const skills =
        record.skills === undefined
            ? []
            : arrayOf(record.skills, 'extension skills').map((item) => readExtensionSkill(item))
    return { settings, themes, rules, skills }
}

function readExtensionSkill(value: unknown): ExtensionSkill {
    const record = objectOf(value, 'extension skill')
    return {
        name: requiredText(record, 'name', 'extension skill'),
        description: requiredText(record, 'description', 'extension skill'),
    }
}

function readExtensionSetting(value: unknown): ExtensionSetting {
    const record = objectOf(value, 'extension setting')
    rejectSecretFields(record, 'extension setting', allowedSettingSecretFields)
    const key = requiredText(record, 'key', 'extension setting')
    if (forbiddenPrototypeKeys.has(key) || !settingKeyPattern.test(key)) {
        throw unreadable('extension setting key')
    }
    const label = requiredText(record, 'label', 'extension setting')
    const type = requiredText(record, 'type', 'extension setting')
    if (!settingTypeSet.has(type)) throw unreadable('extension setting type')
    const help = record.help === undefined ? '' : text(record, 'help', 'extension setting')
    const choices =
        record.choices === undefined ? [] : textArray(record.choices, 'extension setting choices')
    const rawDefault = record.default === undefined ? null : nullableText(record, 'default', 'extension setting')
    if (type === 'secret' && rawDefault !== null) {
        throw unreadable('extension setting')
    }
    return {
        key,
        label,
        type: type as ExtensionSettingType,
        help,
        choices,
        default: rawDefault,
    }
}

function readExtensionThemeSummary(value: unknown): ExtensionThemeSummary {
    const record = objectOf(value, 'extension theme')
    rejectSecretFields(record, 'extension theme')
    return {
        id: requiredText(record, 'id', 'extension theme'),
        name: requiredText(record, 'name', 'extension theme'),
        intent: requiredText(record, 'intent', 'extension theme'),
    }
}

function readExtensionRule(value: unknown): BotRuleBody {
    const record = objectOf(value, 'extension rule')
    rejectSecretFields(record, 'extension rule')
    const name = requiredText(record, 'name', 'extension rule')
    const enabled = flag(record, 'enabled', 'extension rule')
    const checkpoint = requiredText(record, 'checkpoint', 'extension rule')
    const effect = requiredText(record, 'effect', 'extension rule')
    if (!ruleCheckpoints.has(checkpoint)) throw unreadable('extension rule checkpoint')
    if (!ruleEffects.has(effect)) throw unreadable('extension rule effect')
    const rawConditions = record.conditions === null || record.conditions === undefined ? [] : record.conditions
    const conditions = arrayOf(rawConditions, 'extension rule conditions').map((item) => readRuleCondition(item))
    const rule: BotRuleBody = {
        name,
        enabled,
        checkpoint,
        effect,
        conditions,
    }
    if (record.position !== undefined && record.position !== null && record.position !== '') {
        rule.position = readInteger(record.position, 'extension rule position')
    }
    if (typeof record.locked === 'boolean') rule.locked = record.locked
    else if (record.locked !== undefined && record.locked !== null) throw unreadable('extension rule locked')
    return rule
}

function readRuleCondition(value: unknown): RuleCondition {
    const record = objectOf(value, 'extension rule condition')
    rejectSecretFields(record, 'extension rule condition')
    const kind = requiredText(record, 'kind', 'extension rule condition')
    const condition: RuleCondition = { kind }
    if (Array.isArray(record.tools)) condition.tools = rawStrings(record.tools, 'extension rule condition')
    if (Array.isArray(record.toolKinds)) condition.toolKinds = rawStrings(record.toolKinds, 'extension rule condition')
    if (typeof record.argument === 'string' && record.argument) condition.argument = record.argument
    if (Array.isArray(record.entries)) condition.entries = rawStrings(record.entries, 'extension rule condition')
    if (typeof record.pattern === 'string' && record.pattern) condition.pattern = record.pattern
    if (typeof record.builtin === 'string' && record.builtin) condition.builtin = record.builtin
    if (typeof record.from === 'string' && record.from) condition.from = record.from
    if (typeof record.to === 'string' && record.to) condition.to = record.to
    if (Array.isArray(record.weekdays)) condition.weekdays = rawStrings(record.weekdays, 'extension rule condition')
    if (typeof record.timeZone === 'string' && record.timeZone) condition.timeZone = record.timeZone
    if (typeof record.counter === 'string' && record.counter) condition.counter = record.counter
    const limit = optionalFiniteNumber(record.limit, 'extension rule condition limit')
    if (limit !== null) condition.limit = limit
    if (typeof record.statement === 'string' && record.statement) condition.statement = record.statement
    const minConfidence = optionalFiniteNumber(record.minConfidence, 'extension rule condition minConfidence')
    if (minConfidence !== null) condition.minConfidence = minConfidence
    return condition
}

function readFilledSettings(
    value: unknown,
    declaredSettings: readonly ExtensionSetting[],
): Record<string, string> {
    const record = objectOf(value, 'extension filledSettings')
    const nonSecretKeys = new Set<string>(
        declaredSettings.filter((setting) => setting.type !== 'secret').map((setting) => setting.key),
    )
    const out: Record<string, string> = {}
    for (const [key, item] of Object.entries(record)) {
        if (forbiddenPrototypeKeys.has(key) || !settingKeyPattern.test(key)) {
            throw unreadable('extension filledSettings')
        }
        if (!nonSecretKeys.has(key)) {
            throw unreadable('extension filledSettings')
        }
        if (typeof item !== 'string') {
            throw unreadable('extension filledSettings')
        }
        out[key] = item
    }
    return out
}

function readExtensionConnectionBase(record: Record<string, unknown>, what: string) {
    rejectSecretFields(record, what)
    const auth = requiredText(record, 'auth', what)
    if (!authKindSet.has(auth)) throw unreadable(`${what} auth`)
    const url = requiredText(record, 'url', what)
    if (!/^https?:\/\//i.test(url)) throw unreadable(`${what} url`)
    return {
        name: requiredText(record, 'name', what),
        url,
        host: requiredText(record, 'host', what),
        auth: auth as ExtensionAuthKind,
        headerName: nullableNonEmptyText(record, 'headerName', what),
        isLocal: flag(record, 'isLocal', what),
        available: flag(record, 'available', what),
        dependsOnSettings:
            record.dependsOnSettings === undefined ? false : flag(record, 'dependsOnSettings', what),
        asksForHeader: record.asksForHeader === undefined ? false : flag(record, 'asksForHeader', what),
    }
}

function readExtensionConnectionPreview(value: unknown): ExtensionConnectionPreview {
    const record = objectOf(value, 'extension connection preview')
    const base = readExtensionConnectionBase(record, 'extension connection preview')
    const suggestedTools =
        record.suggestedTools === undefined
            ? []
            : arrayOf(record.suggestedTools, 'extension suggested tools').map((item) => readSuggestedTool(item))
    return {
        ...base,
        suggestedTools,
    }
}

function readExtensionConnectionSummary(value: unknown): ExtensionConnectionSummary {
    const record = objectOf(value, 'extension connection')
    const base = readExtensionConnectionBase(record, 'extension connection')
    const connectionId =
        record.connectionId === undefined || record.connectionId === null
            ? null
            : requireUuid(record.connectionId, 'extension connectionId')
    const rawStatus =
        record.status === undefined || record.status === null
            ? null
            : requiredText(record, 'status', 'extension connection')
    if (rawStatus !== null && !statusSet.has(rawStatus)) {
        throw unreadable('extension connection status')
    }
    if (connectionId === null && rawStatus !== null) {
        throw unreadable('extension connection status')
    }
    const problem =
        record.problem === undefined || record.problem === null
            ? null
            : nullableText(record, 'problem', 'extension connection')
    const tools =
        record.tools === undefined
            ? []
            : arrayOf(record.tools, 'extension tools').map((item) => readToolStatus(item))
    return {
        ...base,
        connectionId,
        status: rawStatus as ExtensionConnectionStatus | null,
        problem,
        tools,
    }
}

function readSuggestedTool(value: unknown): ExtensionSuggestedTool {
    const record = objectOf(value, 'extension suggested tool')
    rejectSecretFields(record, 'extension suggested tool')
    return {
        name: requiredText(record, 'name', 'extension suggested tool'),
        why: record.why === undefined ? '' : text(record, 'why', 'extension suggested tool'),
    }
}

function readToolStatus(value: unknown): ExtensionToolStatus {
    const record = objectOf(value, 'extension tool')
    rejectSecretFields(record, 'extension tool')
    const toolId =
        record.toolId === undefined || record.toolId === null
            ? null
            : requireUuid(record.toolId, 'extension toolId')
    return {
        name: requiredText(record, 'name', 'extension tool'),
        why: text(record, 'why', 'extension tool'),
        toolId,
    }
}

function validatePackageObject(record: Record<string, unknown>) {
    assertAllowedKeys(record, allowedPackageKeys)
    if (record.version !== extensionFileVersion) {
        throw new ExtensionProblem('Choose a version 2 DroverHand extension file.')
    }
    if (typeof record.id !== 'string' || !packageIdPattern.test(record.id)) {
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
    if (
        typeof record.name !== 'string' ||
        !record.name.trim() ||
        record.name.length > extensionMaxNameLength
    ) {
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
    if (
        record.description !== undefined &&
        (typeof record.description !== 'string' || record.description.length > extensionMaxDescriptionLength)
    ) {
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
    if (record.settings !== undefined) {
        if (!Array.isArray(record.settings) || record.settings.length > extensionMaxSettings) {
            throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
        }
        const seenKeys = new Set<string>()
        for (const item of record.settings) {
            if (!isPlainObject(item)) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            assertAllowedKeys(item, allowedSettingKeys)
            if (
                typeof item.key !== 'string' ||
                forbiddenPrototypeKeys.has(item.key) ||
                !settingKeyPattern.test(item.key) ||
                seenKeys.has(item.key)
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            seenKeys.add(item.key)
            if (
                typeof item.label !== 'string' ||
                !item.label.trim() ||
                item.label.length > extensionMaxSettingLabelLength
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (typeof item.type !== 'string' || !settingTypeSet.has(item.type)) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (
                item.help !== undefined &&
                (typeof item.help !== 'string' || item.help.length > extensionMaxSettingHelpLength)
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (item.choices !== undefined) {
                if (!Array.isArray(item.choices) || item.choices.length > extensionMaxChoices) {
                    throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                }
                for (const choice of item.choices) {
                    if (typeof choice !== 'string' || !choice.trim() || choice.length > extensionMaxChoiceLength) {
                        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                    }
                }
            }
            if (item.default !== undefined && item.default !== null) {
                if (item.type === 'secret' || typeof item.default !== 'string') {
                    throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                }
            }
        }
    }
    if (
        !Array.isArray(record.contents) ||
        record.contents.length === 0 ||
        record.contents.length > extensionMaxContents
    ) {
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
    let recipes = 0
    let themes = 0
    let rules = 0
    let skills = 0
    for (const part of record.contents) {
        if (!isPlainObject(part) || typeof part.kind !== 'string') {
            throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
        }
        if (part.kind === 'bot') {
            throw new ExtensionProblem('A bot belongs on the Bots screen, not in an extension file.')
        }
        if (part.kind === 'mcp_connection') {
            recipes += 1
            if (recipes > 1) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            assertAllowedKeys(part, allowedRecipeKeys)
            if (
                typeof part.name !== 'string' ||
                !part.name.trim() ||
                part.name.length > extensionMaxNameLength ||
                typeof part.url !== 'string' ||
                !part.url.trim()
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (part.auth !== undefined && (typeof part.auth !== 'string' || !authKindSet.has(part.auth))) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (
                part.headerName !== undefined &&
                part.headerName !== null &&
                typeof part.headerName !== 'string'
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (
                part.headerTemplate !== undefined &&
                part.headerTemplate !== null &&
                typeof part.headerTemplate !== 'string'
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (part.suggestedTools !== undefined) {
                if (!Array.isArray(part.suggestedTools) || part.suggestedTools.length > extensionMaxSuggestedTools) {
                    throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                }
                for (const tool of part.suggestedTools) {
                    if (!isPlainObject(tool)) {
                        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                    }
                    assertAllowedKeys(tool, allowedSuggestedKeys)
                    if (
                        typeof tool.name !== 'string' ||
                        !tool.name.trim() ||
                        tool.name.length > extensionMaxNameLength
                    ) {
                        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                    }
                    if (
                        tool.why !== undefined &&
                        (typeof tool.why !== 'string' || tool.why.length > extensionMaxToolWhyLength)
                    ) {
                        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
                    }
                }
            }
            continue
        }
        if (part.kind === 'theme') {
            themes += 1
            if (themes > extensionMaxThemes) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            assertAllowedKeys(part, allowedThemePartKeys)
            if (!isPlainObject(part.theme)) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            continue
        }
        if (part.kind === 'rule') {
            rules += 1
            if (rules > extensionMaxRules) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            assertAllowedKeys(part, allowedRulePartKeys)
            if (
                typeof part.name !== 'string' ||
                !part.name.trim() ||
                typeof part.checkpoint !== 'string' ||
                typeof part.effect !== 'string'
            ) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            if (part.conditions !== undefined && !Array.isArray(part.conditions)) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            continue
        }
        if (part.kind === 'skill') {
            skills += 1
            assertAllowedKeys(part, allowedSkillPartKeys)
            if (skills > extensionMaxSkills || typeof part.document !== 'string' || !part.document.trim()) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            continue
        }
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
}

function assertSafeTree(value: unknown, depth: number) {
    if (typeof value === 'string') {
        if (value.includes('\0') || hasLoneSurrogate(value)) {
            throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
        }
        return
    }
    if (depth > extensionMaxNestingDepth) {
        throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
    }
    if (Array.isArray(value)) {
        for (const item of value) {
            if (typeof item === 'string' || (item && typeof item === 'object')) {
                assertSafeTree(item, depth + 1)
            }
        }
        return
    }
    if (isPlainObject(value)) {
        for (const key of Object.keys(value)) {
            if (forbiddenPrototypeKeys.has(key) || key.includes('\0') || hasLoneSurrogate(key)) {
                throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
            }
            const child = value[key]
            if (typeof child === 'string' || (child && typeof child === 'object')) {
                assertSafeTree(child, depth + 1)
            }
        }
    }
}

function assertAllowedKeys(record: Record<string, unknown>, allowed: ReadonlySet<string>) {
    for (const key of Object.keys(record)) {
        if (forbiddenPrototypeKeys.has(key) || !allowed.has(key)) {
            throw new ExtensionProblem('The extension file is invalid or uses an unsupported feature.')
        }
    }
}

function looksLikeBotFile(record: Record<string, unknown>): boolean {
    return (
        record.version === 1 &&
        typeof record.name === 'string' &&
        typeof record.instructions === 'string' &&
        !('contents' in record)
    )
}

function emptyParts(): ExtensionParts {
    return { settings: [], themes: [], rules: [], skills: [] }
}

function rejectSecretFields(
    record: Record<string, unknown>,
    field: string,
    allowed: ReadonlySet<string> = emptyAllowed,
) {
    for (const name of Object.keys(record)) {
        if (forbiddenPrototypeKeys.has(name)) {
            throw unreadable(field)
        }
        if (!allowed.has(name) && secretField.test(name)) {
            throw unreadable(field)
        }
    }
}

function objectOf(value: unknown, what: string): Record<string, unknown> {
    if (!isPlainObject(value)) throw unreadable(what)
    return value
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function arrayOf(value: unknown, what: string): unknown[] {
    if (!Array.isArray(value)) throw unreadable(what)
    return value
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
    return value
}

function nullableNonEmptyText(record: Record<string, unknown>, name: string, what: string): string | null {
    const value = record[name]
    if (value === null || value === undefined) return null
    if (typeof value !== 'string' || !value.trim()) throw unreadable(`${what} ${name}`)
    return value
}

function flag(record: Record<string, unknown>, name: string, what: string): boolean {
    const value = record[name]
    if (typeof value !== 'boolean') throw unreadable(`${what} ${name}`)
    return value
}

function textArray(value: unknown, what: string): string[] {
    const items = arrayOf(value, what)
    const out: string[] = []
    for (const item of items) {
        if (typeof item !== 'string' || !item.trim()) throw unreadable(what)
        out.push(item)
    }
    return out
}

function rawStrings(value: unknown[], what: string): string[] {
    const out: string[] = []
    for (const item of value) {
        if (typeof item !== 'string') throw unreadable(what)
        out.push(item)
    }
    return out
}

function readInteger(value: unknown, what: string): number {
    const parsed = typeof value === 'number' ? value : typeof value === 'string' && value ? Number(value) : NaN
    if (!Number.isInteger(parsed)) throw unreadable(what)
    return parsed
}

function optionalFiniteNumber(value: unknown, what: string): number | null {
    if (value === undefined || value === null || value === '') return null
    const parsed = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN
    if (!Number.isFinite(parsed)) throw unreadable(what)
    return parsed
}

function isNonZeroUuid(value: unknown): value is string {
    return typeof value === 'string' && isUuid(value) && value !== emptyUuid
}

function requireUuid(value: unknown, what: string): string {
    if (!isNonZeroUuid(value)) throw unreadable(what)
    return value
}

function hasAsciiControl(value: string): boolean {
    for (let index = 0; index < value.length; index += 1) {
        const code = value.charCodeAt(index)
        if (code < 32 || code === 127) return true
    }
    return false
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

function decodeUtf8Strict(bytes: Uint8Array): string {
    let out = ''
    for (let index = 0; index < bytes.byteLength; ) {
        const b0 = bytes[index++]!
        if (b0 < 0x80) {
            out += String.fromCharCode(b0)
            continue
        }
        if (b0 >= 0xc2 && b0 <= 0xdf) {
            if (index >= bytes.byteLength) throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            const b1 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80) throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            out += String.fromCharCode(((b0 & 0x1f) << 6) | (b1 & 0x3f))
            continue
        }
        if (b0 >= 0xe0 && b0 <= 0xef) {
            if (index + 1 >= bytes.byteLength) {
                throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            }
            const b1 = bytes[index++]!
            const b2 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80 || (b2 & 0xc0) !== 0x80) {
                throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            }
            const cp = ((b0 & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f)
            if (cp < 0x800 || (cp >= 0xd800 && cp <= 0xdfff)) {
                throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            }
            out += String.fromCharCode(cp)
            continue
        }
        if (b0 >= 0xf0 && b0 <= 0xf4) {
            if (index + 2 >= bytes.byteLength) {
                throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            }
            const b1 = bytes[index++]!
            const b2 = bytes[index++]!
            const b3 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80 || (b2 & 0xc0) !== 0x80 || (b3 & 0xc0) !== 0x80) {
                throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            }
            const cp = ((b0 & 0x07) << 18) | ((b1 & 0x3f) << 12) | ((b2 & 0x3f) << 6) | (b3 & 0x3f)
            if (cp < 0x10000 || cp > 0x10ffff) {
                throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
            }
            const offset = cp - 0x10000
            out += String.fromCharCode(0xd800 + (offset >> 10), 0xdc00 + (offset & 0x3ff))
            continue
        }
        throw new ExtensionProblem('Choose a valid UTF-8 DroverHand extension file.')
    }
    return out
}

function unreadable(field: string): ExtensionProblem {
    return new ExtensionProblem(`The server’s ${field} could not be read.`)
}
