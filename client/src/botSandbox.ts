// Contract v1 sandbox editing: typed policy, network, desktop, idle, sharing, and size preservation,
// plus staged sandbox/screen grants that apply only after the definition save.

import {
    type BotDefinition,
    type toCrewDefinition,
    type DefinitionEdits,
    type DefinitionLocks,
    type SandboxSettings,
    type SandboxSettingsEdit,
    DefinitionProblem,
    lockProblem,
    previewDefinition,
} from './botDefinition.ts'
import { type CrewTool, type GrantWord, grantProblem } from './botToolGrants.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const hostPattern = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/
const policies = ['none', 'private', 'subtree', 'named'] as const
const networks = ['off', 'allowlist', 'open'] as const
const namedSizes = ['small', 'standard', 'large'] as const

export const maxAllowedHosts = 50
export const leastCustomCpu = 1
export const leastCustomMemoryMb = 256

export const sandboxTools = [
    'sandbox.run',
    'sandbox.read_file',
    'sandbox.write_file',
    'sandbox.list_files',
    'sandbox.share_file',
] as const

export const screenTools = [
    'computer.screenshot',
    'computer.click',
    'computer.type',
    'computer.key',
    'computer.scroll',
] as const

export class SandboxGrantError extends Error {
    readonly status: number
    readonly definitionSaved: boolean
    readonly applied: { toolId: string; grant: GrantWord }[]
    readonly remaining: StagedGrants
    readonly retryable: boolean
    readonly definition: ReturnType<typeof toCrewDefinition> | null

    constructor(
        message: string,
        status: number,
        applied: { toolId: string; grant: GrantWord }[],
        remaining: StagedGrants,
        definition: ReturnType<typeof toCrewDefinition> | null,
    ) {
        super(message)
        this.name = 'SandboxGrantError'
        this.status = status
        this.definitionSaved = definition !== null
        this.applied = applied
        this.remaining = remaining
        this.retryable = status === 0 || status >= 500
        this.definition = definition
    }
}

export class SandboxProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'SandboxProblem'
    }
}

export type SandboxPolicy = (typeof policies)[number]
export type SandboxNetwork = (typeof networks)[number]
export type ToolStanding = 'unknown' | 'notAllowed' | 'partial' | 'allowed' | 'allowedOnSave' | 'parentForbids'
export type StagedGrants = Record<string, GrantWord>

export type SandboxSizeOption = { name: string; label: string; cpu: number; memoryMb: number | null }

export type SandboxOptions = {
    available: boolean
    openNetwork: boolean
    maxIdleMinutes: number
    desktop: boolean
    networks: string[] | null
    pauseKeepsProcesses: boolean
    sizes: SandboxSizeOption[] | null
    maxCpu: number | null
    maxMemoryMb: number | null
    customSize: boolean
    terminal: boolean
}

export type SandboxStatus = {
    screenStream?: boolean
    available: boolean
    hasSandbox: boolean
    state: string
    lastUsedAt: string | null
    desktop: boolean
    botWorking: boolean
    desktopOffered: boolean
    startFailed: boolean
    pauseKeepsProcesses: boolean
    pausedByPersonAt: string | null
    terminal?: boolean
}

export type GitAccess = {
    host: string
    hostName: string
    login: string
    access: string
    repositories: string[]
}

export type SandboxEdit = {
    sandboxPolicy?: string
    sandboxSharedWith?: string[]
    network?: string
    allowedHosts?: string[] | string
    idleTimeoutMinutes?: number | string | null
    desktop?: boolean
    size?: string | null
    cpu?: number | null
    memoryMb?: number | null
}

export type GrantStanding = {
    standing: ToolStanding
    asks: boolean
    forbidder: string | null
    action: string | null
}

export function botIdOf(args: Record<string, unknown>): string {
    return idOf(args.bot, 'Choose a bot first.')
}

export function parseHosts(value: unknown): string[] {
    const raw = Array.isArray(value)
        ? value.map((item) => (typeof item === 'string' ? item : ''))
        : typeof value === 'string'
          ? value.split(/[\n, ]+/)
          : []
    const hosts: string[] = []
    for (const item of raw) {
        const host = item.trim().toLowerCase()
        if (!host) continue
        if (!hosts.includes(host)) hosts.push(host)
    }
    return hosts
}

export function hostProblem(host: string): string | null {
    if (!host || host.includes('://') || host.includes('/') || host.includes(':') || !hostPattern.test(host) || host.length > 253) {
        const named = host.trim() ? host : 'A blank entry'
        return `${named} is not a host name. Write it like example.com, with no address scheme or path.`
    }
    return null
}

export function readSandboxOptions(value: unknown): SandboxOptions {
    const record = objectOf(value, 'sandbox options')
    return {
        available: bool(record, 'available'),
        openNetwork: bool(record, 'openNetwork'),
        maxIdleMinutes: whole(record, 'maxIdleMinutes'),
        desktop: bool(record, 'desktop'),
        networks: optionalStrings(record, 'networks'),
        pauseKeepsProcesses: record.pauseKeepsProcesses !== false,
        sizes: record.sizes == null ? null : readSizes(record.sizes),
        maxCpu: optionalWhole(record, 'maxCpu'),
        maxMemoryMb: optionalWhole(record, 'maxMemoryMb'),
        customSize: record.customSize === true,
        terminal: record.terminal === true,
    }
}

export function readSandboxStatus(value: unknown): SandboxStatus {
    const record = objectOf(value, 'sandbox')
    return {
        available: bool(record, 'available'),
        hasSandbox: bool(record, 'hasSandbox'),
        state: text(record, 'state'),
        ...(typeof record.screenStream === 'boolean' && { screenStream: record.screenStream }),
        lastUsedAt: optionalText(record, 'lastUsedAt'),
        desktop: bool(record, 'desktop'),
        botWorking: bool(record, 'botWorking'),
        desktopOffered: bool(record, 'desktopOffered'),
        startFailed: record.startFailed === true,
        pauseKeepsProcesses: record.pauseKeepsProcesses !== false,
        pausedByPersonAt: optionalText(record, 'pausedByPersonAt'),
        ...(typeof record.terminal === 'boolean' && { terminal: record.terminal }),
    }
}

export function readGitAccess(value: unknown): GitAccess[] {
    if (!Array.isArray(value)) throw unreadable('git access')
    return value.map((item) => {
        const record = objectOf(item, 'git access')
        return {
            host: text(record, 'host'),
            hostName: text(record, 'hostName'),
            login: text(record, 'login'),
            access: text(record, 'access'),
            repositories: strings(record, 'repositories'),
        }
    })
}

export function gitLine(access: GitAccess[]): string | null {
    if (access.length === 0) return null
    return `Git: ${access.map((item) => `${item.login} (${item.access})`).join(', ')}`
}

export function offeredNetworks(options: SandboxOptions, stored: string): string[] {
    const listed = options.networks?.length
        ? options.networks.filter((item) => networks.includes(item as SandboxNetwork))
        : networks.filter((item) => item !== 'open' || options.openNetwork)
    if (stored === 'open' && !listed.includes('open')) return [...listed, 'open']
    return listed
}

export function sandboxEditsFromAction(args: Record<string, unknown>, saved: BotDefinition): DefinitionEdits {
    const edit = readSandboxEdit(args)
    const edits: DefinitionEdits = {}
    if (edit.sandboxPolicy !== undefined) {
        if (!policies.includes(edit.sandboxPolicy as SandboxPolicy)) {
            throw new SandboxProblem('A sandbox is none, private, subtree, or named.')
        }
        edits.sandboxPolicy = edit.sandboxPolicy
    }
    const policy = edits.sandboxPolicy ?? saved.sandboxPolicy
    if (edit.sandboxSharedWith !== undefined || (edits.sandboxPolicy !== undefined && policy !== 'named')) {
        const shared = policy === 'named' ? uniqueIds(edit.sandboxSharedWith ?? saved.sandboxSharedWith, saved.id) : []
        edits.sandboxSharedWith = shared
    }
    const settings = settingsEdit(edit, saved.sandboxSettings)
    if (settings) edits.sandboxSettings = settings
    return edits
}

export function preserveSize(saved: SandboxSettings, edit?: SandboxSettingsEdit): SandboxSettingsEdit {
    const next: SandboxSettingsEdit = { ...(edit ?? {}) }
    if (!('size' in next)) next.size = saved.size
    if (!('cpu' in next)) next.cpu = saved.cpu
    if (!('memoryMb' in next)) next.memoryMb = saved.memoryMb
    if (!('screenReader' in next)) next.screenReader = saved.screenReader
    return next
}

export function validateSandbox(
    saved: BotDefinition,
    edits: DefinitionEdits,
    locks: DefinitionLocks | undefined,
    options: SandboxOptions,
): string | null {
    let merged: BotDefinition
    try {
        merged = previewDefinition(saved, edits)
    } catch (error) {
        if (error instanceof DefinitionProblem) return error.message
        throw error
    }
    if (!policies.includes(merged.sandboxPolicy as SandboxPolicy)) return 'A sandbox is none, private, subtree, or named.'
    if (!networks.includes(merged.sandboxSettings.network as SandboxNetwork)) {
        return 'Sandbox network access is off, allowlist, or open.'
    }
    const locked = lockProblem(merged, locks)
    if (locked) return locked
    if (sandboxChanged(saved, merged)) {
        const settingsProblem = settingsProblemOf(saved, merged, options)
        if (settingsProblem) return settingsProblem
        const shareProblem = sharingProblem(merged)
        if (shareProblem) return shareProblem
    }
    return sizeEditProblem(saved, edits, options)
}

export function sandboxDirty(saved: BotDefinition, edits: DefinitionEdits, staged: StagedGrants): boolean {
    const merged = previewDefinition(saved, edits)
    return (
        merged.sandboxPolicy !== saved.sandboxPolicy ||
        canonical(merged.sandboxSettings) !== canonical(saved.sandboxSettings) ||
        canonical(merged.sandboxSharedWith) !== canonical(saved.sandboxSharedWith) ||
        Object.keys(staged).length > 0
    )
}

export function retiresSandbox(saved: BotDefinition, edits: DefinitionEdits): boolean {
    const merged = previewDefinition(saved, edits)
    return (
        merged.sandboxSettings.desktop !== saved.sandboxSettings.desktop ||
        (merged.sandboxPolicy !== saved.sandboxPolicy && (saved.sandboxPolicy === 'subtree' || merged.sandboxPolicy === 'subtree'))
    )
}

export function readStagedGrants(value: unknown): StagedGrants {
    if (value == null) return {}
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new SandboxProblem('Staged grants could not be read.')
    const staged: StagedGrants = {}
    for (const [toolId, grant] of Object.entries(value as Record<string, unknown>)) {
        if (!uuidPattern.test(toolId) || toolId === emptyId) throw new SandboxProblem('Choose a tool first.')
        if (grant !== 'off' && grant !== 'ask' && grant !== 'allow') throw new SandboxProblem('Set a tool to off, ask, or allow.')
        staged[toolId] = grant
    }
    return staged
}

export function stageTools(tools: CrewTool[], names: readonly string[], staged: StagedGrants): StagedGrants {
    const next = { ...staged }
    for (const entry of entries(tools, names)) {
        if (entry.ceiling === 'off' || effective(entry, next) !== 'off') continue
        next[entry.toolId] = entry.ceiling === 'ask' ? 'ask' : 'allow'
    }
    return next
}

export function dropStaged(staged: StagedGrants): StagedGrants {
    void staged
    return {}
}

export function standingOf(tools: CrewTool[] | null, names: readonly string[], staged: StagedGrants): GrantStanding {
    const listed = tools ?? []
    const found = entries(listed, names)
    if (found.length === 0) return { standing: 'unknown', asks: false, forbidder: null, action: null }
    const open = found.filter((entry) => entry.ceiling !== 'off')
    if (open.length === 0) {
        return {
            standing: 'parentForbids',
            asks: false,
            forbidder: found.map((entry) => entry.ceilingBotName).find((name) => !!name) ?? null,
            action: null,
        }
    }
    const off = open.filter((entry) => effective(entry, staged) === 'off')
    const asks = open.some((entry) => effective(entry, staged) === 'ask')
    const screen = names[0]?.startsWith('computer.') === true
    if (off.length === open.length) {
        return { standing: 'notAllowed', asks, forbidder: null, action: screen ? 'Allow screen tools' : 'Allow sandbox tools' }
    }
    if (off.length > 0) {
        return {
            standing: 'partial',
            asks,
            forbidder: null,
            action: screen ? 'Allow remaining screen tools' : 'Allow remaining sandbox tools',
        }
    }
    if (open.some((entry) => entry.toolId in staged)) {
        return { standing: 'allowedOnSave', asks, forbidder: null, action: null }
    }
    return { standing: 'allowed', asks, forbidder: null, action: 'Open the Tools section' }
}

export function grantTargets(tools: CrewTool[], staged: StagedGrants): { toolId: string; grant: GrantWord }[] {
    const byId = new Map(tools.map((tool) => [tool.toolId, tool]))
    return Object.keys(staged)
        .sort()
        .map((toolId) => {
            const grant = staged[toolId]
            const tool = byId.get(toolId)
            if (!tool) throw new SandboxProblem('That tool is gone.')
            if (tool.grant !== 'off' && tool.grant !== grant) throw new SandboxProblem('Tool access changed. Review the pending grants again.')
            const problem = grantProblem(tool, grant)
            if (problem) throw new SandboxProblem(problem)
            return { toolId, grant }
        })
}

export function remainingAfter(staged: StagedGrants, applied: { toolId: string }[]): StagedGrants {
    const done = new Set(applied.map((item) => item.toolId))
    const remaining: StagedGrants = {}
    for (const [toolId, grant] of Object.entries(staged)) {
        if (!done.has(toolId)) remaining[toolId] = grant
    }
    return remaining
}

function readSandboxEdit(args: Record<string, unknown>): SandboxEdit {
    const edit: SandboxEdit = {}
    if (typeof args.sandboxPolicy === 'string') edit.sandboxPolicy = args.sandboxPolicy
    if (Array.isArray(args.sandboxSharedWith)) {
        edit.sandboxSharedWith = args.sandboxSharedWith.filter((item): item is string => typeof item === 'string')
    }
    const nested = isRecord(args.sandboxSettings) ? args.sandboxSettings : isRecord(args.sandbox) ? args.sandbox : null
    if (typeof args.network === 'string') edit.network = args.network
    if ('allowedHosts' in args) edit.allowedHosts = args.allowedHosts as string[] | string
    if ('idleTimeoutMinutes' in args) edit.idleTimeoutMinutes = args.idleTimeoutMinutes as number | string | null
    if (typeof args.desktop === 'boolean') edit.desktop = args.desktop
    if (nested) {
        if (typeof nested.network === 'string') edit.network = nested.network
        if ('allowedHosts' in nested) edit.allowedHosts = nested.allowedHosts as string[] | string
        if ('idleTimeoutMinutes' in nested) edit.idleTimeoutMinutes = nested.idleTimeoutMinutes as number | string | null
        if (typeof nested.desktop === 'boolean') edit.desktop = nested.desktop
        if ('size' in nested) edit.size = nested.size == null ? null : String(nested.size)
        if ('cpu' in nested) edit.cpu = nested.cpu == null ? null : Number(nested.cpu)
        if ('memoryMb' in nested) edit.memoryMb = nested.memoryMb == null ? null : Number(nested.memoryMb)
    }
    if ('size' in args) edit.size = args.size == null ? null : String(args.size)
    for (const key of ['cpu', 'memoryMb'] as const) {
        if (!(key in args)) continue
        const value = args[key]
        if (value == null || value === '') edit[key] = null
        else if (/^\d+$/.test(String(value)) && Number.isSafeInteger(Number(value))) edit[key] = Number(value)
        else throw new SandboxProblem('Use whole numbers for cores and memory.')
    }
    return edit
}

function settingsEdit(edit: SandboxEdit, saved: SandboxSettings): SandboxSettingsEdit | undefined {
    const next: SandboxSettingsEdit = {}
    if (edit.network !== undefined) next.network = edit.network
    if (edit.allowedHosts !== undefined) next.allowedHosts = parseHosts(edit.allowedHosts)
    if (edit.idleTimeoutMinutes !== undefined) next.idleTimeoutMinutes = idleOf(edit.idleTimeoutMinutes)
    if (edit.desktop !== undefined) next.desktop = edit.desktop
    const sizeEdited = 'size' in edit || 'cpu' in edit || 'memoryMb' in edit
    if (sizeEdited) {
        if ('size' in edit) next.size = emptyToNull(edit.size?.trim() ?? '')
        if ('cpu' in edit) next.cpu = edit.cpu ?? null
        if ('memoryMb' in edit) next.memoryMb = edit.memoryMb ?? null
        if (next.size !== 'custom') {
            next.cpu = null
            next.memoryMb = null
        }
    }
    if (Object.keys(next).length === 0) return undefined
    return preserveSize(saved, next)
}

function settingsProblemOf(saved: BotDefinition, merged: BotDefinition, options: SandboxOptions): string | null {
    const settings = merged.sandboxSettings
    if (settings.allowedHosts.length > maxAllowedHosts) return `A sandbox may reach at most ${maxAllowedHosts} named hosts.`
    for (const host of settings.allowedHosts) {
        const problem = hostProblem(host)
        if (problem) return problem
    }
    const idle = settings.idleTimeoutMinutes
    if (idle !== null && (!Number.isInteger(idle) || idle < 1 || idle > options.maxIdleMinutes)) {
        return `A sandbox stops after 1 to ${options.maxIdleMinutes} idle minutes on this server.`
    }
    const settingsSent =
        canonical(saved.sandboxSettings) !== canonical(settings)
    if (!settingsSent) return null
    if (settings.network === 'open' && !options.openNetwork) {
        return 'This server does not let a sandbox reach the open internet. Choose Off or Named hosts.'
    }
    const offered = offeredNetworks(options, saved.sandboxSettings.network)
    if (!offered.includes(settings.network) && settings.network !== saved.sandboxSettings.network) {
        return settings.network === 'open'
            ? 'This server does not let a sandbox reach the open internet. Choose Off or Named hosts.'
            : 'This server does not offer that sandbox network.'
    }
    if (settings.desktop && !options.desktop) {
        return 'This server does not offer sandboxes with a screen. Turn Desktop off.'
    }
    return null
}

function sizeEditProblem(saved: BotDefinition, edits: DefinitionEdits, options: SandboxOptions): string | null {
    const edit = edits.sandboxSettings
    if (!edit || (!('size' in edit) && !('cpu' in edit) && !('memoryMb' in edit))) return null
    const merged = previewDefinition(saved, edits).sandboxSettings
    if (merged.size === saved.sandboxSettings.size && merged.cpu === saved.sandboxSettings.cpu && merged.memoryMb === saved.sandboxSettings.memoryMb) {
        return null
    }
    if (merged.size == null) {
        return merged.cpu == null && merged.memoryMb == null ? null : 'Cores and memory are only for a custom size. Choose Custom, or clear them.'
    }
    if (merged.size === 'custom') {
        if (!options.customSize) return "This server's sandbox provider cannot set a sandbox's size. Set Size to Default."
        if (merged.cpu == null || merged.cpu < leastCustomCpu) return `A custom size needs at least ${leastCustomCpu} core.`
        if (merged.memoryMb != null && merged.memoryMb < leastCustomMemoryMb) {
            return `A custom size needs at least ${leastCustomMemoryMb} MB of memory.`
        }
        if (options.maxCpu != null && merged.cpu > options.maxCpu) {
            return `This server allows a sandbox of at most ${options.maxCpu} cores and ${options.maxMemoryMb ?? 'any number of'} MB of memory.`
        }
        if (options.maxMemoryMb != null && merged.memoryMb != null && merged.memoryMb > options.maxMemoryMb) {
            return `This server allows a sandbox of at most ${options.maxCpu ?? 'any number of'} cores and ${options.maxMemoryMb} MB of memory.`
        }
        return null
    }
    if (!namedSizes.includes(merged.size as (typeof namedSizes)[number])) {
        return 'This server does not offer that sandbox size. Choose one from the list.'
    }
    if (merged.cpu != null || merged.memoryMb != null) return 'Cores and memory are only for a custom size. Choose Custom, or clear them.'
    if (options.sizes && !options.sizes.some((item) => item.name === merged.size)) {
        return 'This server does not offer that sandbox size. Choose one from the list.'
    }
    return null
}

function sharingProblem(bot: BotDefinition): string | null {
    if (bot.sandboxPolicy !== 'named') return null
    if (bot.sandboxSharedWith.includes(bot.id)) return 'A bot always has its own sandbox. Choose other bots to share it with.'
    for (const id of bot.sandboxSharedWith) {
        if (!uuidPattern.test(id) || id === emptyId) return 'A sandbox can be shared only with bots of this space.'
    }
    return null
}

function sandboxChanged(saved: BotDefinition, merged: BotDefinition): boolean {
    return (
        saved.sandboxPolicy !== merged.sandboxPolicy ||
        canonical(saved.sandboxSettings) !== canonical(merged.sandboxSettings) ||
        canonical(saved.sandboxSharedWith) !== canonical(merged.sandboxSharedWith)
    )
}

function idleOf(value: number | string | null): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number') {
        if (!Number.isInteger(value)) throw new SandboxProblem('The idle time is a whole number.')
        return value
    }
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value.trim())
    throw new SandboxProblem('The idle time is a whole number.')
}

function uniqueIds(values: string[], self: string): string[] {
    const ids = [...new Set(values.map((item) => item.trim()).filter(Boolean))].sort()
    if (ids.includes(self)) throw new SandboxProblem('A bot always has its own sandbox. Choose other bots to share it with.')
    for (const id of ids) {
        if (!uuidPattern.test(id) || id === emptyId) throw new SandboxProblem('A sandbox can be shared only with bots of this space.')
    }
    return ids
}

function entries(tools: CrewTool[], names: readonly string[]): CrewTool[] {
    return tools.filter((tool) => tool.source === 'builtin' && tool.state !== 'missing' && names.includes(tool.name))
}

function effective(entry: CrewTool, staged: StagedGrants): string {
    return staged[entry.toolId] ?? entry.grant
}

function readSizes(value: unknown): SandboxSizeOption[] {
    if (!Array.isArray(value)) throw unreadable('sizes')
    return value.map((item) => {
        const record = objectOf(item, 'sizes')
        return {
            name: text(record, 'name'),
            label: text(record, 'label'),
            cpu: whole(record, 'cpu'),
            memoryMb: optionalWhole(record, 'memoryMb'),
        }
    })
}

function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw new SandboxProblem(missing)
    return value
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

function optionalText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    if (value == null) return null
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function bool(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function strings(record: Record<string, unknown>, field: string): string[] {
    const value = record[field]
    if (value == null) return []
    if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) throw unreadable(field)
    return value
}

function optionalStrings(record: Record<string, unknown>, field: string): string[] | null {
    if (!(field in record) || record[field] == null) return null
    return strings(record, field)
}

function whole(record: Record<string, unknown>, field: string): number {
    const value = optionalWhole(record, field)
    if (value == null) throw unreadable(field)
    return value
}

function optionalWhole(record: Record<string, unknown>, field: string): number | null {
    if (!(field in record) || record[field] == null) return null
    const value = record[field]
    if (typeof value === 'number' && Number.isInteger(value)) return value
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    throw unreadable(field)
}

function emptyToNull(value: string): string | null {
    return value.length === 0 ? null : value
}

function unreadable(field: string): SandboxProblem {
    return new SandboxProblem(`The server’s ${field} could not be read.`)
}

function canonical(value: unknown): string {
    return JSON.stringify(value)
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}
