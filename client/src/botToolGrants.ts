// Contract v1 tool grants and space approvals: project BotToolEntry into the Crew Tool shape,
// and refuse a grant or space level the parent ceiling, always-asks rule, or server floor forbids.

import { serverHint, type Definition } from './toolConnections.ts'
import type { Policy } from './approvals.ts'
import { readApprovals } from './botEditor.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const grantOrder = ['off', 'ask', 'allow'] as const
const spaceLevels = ['writes', 'risky', 'never'] as const

export const unknownGrant = 'Set a tool to off, ask, or allow.'
export const unknownSpaceLevel = 'Choose ask before anything that writes, ask before risky actions, or never ask.'
export const alwaysAsksAllow = 'This tool always needs approval.'

export class GrantProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'GrantProblem'
    }
}

export type GrantWord = (typeof grantOrder)[number]
export type SpaceLevel = (typeof spaceLevels)[number]

/** Crew Tools.tsx row: ListBotTools projected without review snapshots or other unused v1 fields. */
export type CrewTool = {
    toolId: string
    title: string
    name: string
    grant: string
    description: string
    ceiling: string
    ceilingBotName?: string
    source: string
    groupId?: string
    definitionHash?: string
    connectionName?: string
    sensitivity: string
    state: string
    needsReview: boolean
    alwaysAsks: boolean
    setup?: string
    canReview?: boolean
}

export type ApprovalChoice = { level: string; locked: boolean }

/** Search individual tools without changing the groups used to review or save grants. */
export function toolSearchRows<Group extends { name: string; tools: CrewTool[] }>(
    groups: Group[],
    query: string,
): (CrewTool | Group)[] {
    const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
    if (!terms.length) {
        return groups.map((group) => (group.tools.length === 1 &&
            !(group.tools[0].source === 'connection' && group.tools[0].groupId) ? group.tools[0] : group))
    }
    return groups.flatMap((group) =>
        group.tools.filter((tool) => {
            const fields = [tool.title, tool.name, tool.description, tool.connectionName, group.name]
            const searchable = fields.join(' ').toLowerCase()
            return terms.every((term) => searchable.includes(term))
        }),
    )
}

export function botIdOf(args: Record<string, unknown>): string {
    return idOf(args.bot, 'Choose a bot first.')
}

export function toolIdOf(args: Record<string, unknown>): string {
    const value = typeof args.tool === 'string' && args.tool ? args.tool : args.toolId
    return idOf(value, 'Choose a tool first.')
}

export function grantOf(args: Record<string, unknown>): GrantWord {
    const value = args.grant
    if (value === 'off' || value === 'ask' || value === 'allow') return value
    throw new GrantProblem(unknownGrant)
}

export function approvalChoiceOf(args: Record<string, unknown>): ApprovalChoice {
    const level = typeof args.level === 'string' ? args.level : ''
    if (!spaceLevels.some((item) => item === level)) throw new GrantProblem(unknownSpaceLevel)
    if (typeof args.locked !== 'boolean') throw new GrantProblem('Choose whether every bot stays at least this careful.')
    return { level, locked: args.locked }
}

export function readBotTools(value: unknown, includeVersions = false): CrewTool[] {
    if (!Array.isArray(value)) throw unreadable('tools')
    return value.map(item => {
        const tool = readBotTool(item)
        if (includeVersions && tool.source === 'connection' && typeof item.definitionHash === 'string') {
            tool.definitionHash = item.definitionHash
        }
        return tool
    })
}

export function readBotTool(value: unknown): CrewTool {
    const record = objectOf(value, 'tool')
    const tool: CrewTool = {
        toolId: text(record, 'toolId'),
        title: text(record, 'title'),
        name: text(record, 'name'),
        grant: grantWord(record, 'grant'),
        description: typeof record.description === 'string' ? record.description : '',
        ceiling: grantWord(record, 'ceiling'),
        source: text(record, 'source'),
        sensitivity: text(record, 'sensitivity'),
        state: text(record, 'state'),
        needsReview: record.needsReview === true,
        alwaysAsks: record.alwaysAsks === true,
    }
    if (tool.source === 'builtin' && !record.connectionId) {
        tool.groupId = tool.name.startsWith('local.') ? 'local' : 'builtin'
    } else if (tool.source === 'connection' && record.connectionId) {
        tool.groupId = optionalId(record.connectionId) ?? undefined
    }
    if (typeof record.ceilingBotName === 'string' && record.ceilingBotName) tool.ceilingBotName = record.ceilingBotName
    if (typeof record.connectionName === 'string' && record.connectionName) tool.connectionName = record.connectionName
    if (tool.needsReview && record.connectionId && record.definitionHash) tool.canReview = true
    if (typeof record.setup === 'string' && record.setup) tool.setup = record.setup
    return tool
}

export function allowedGrants(tool: CrewTool): GrantWord[] {
    return grantOrder.filter((grant) => grantProblem(tool, grant) === null)
}

export function grantProblem(tool: CrewTool, grant: GrantWord): string | null {
    if (rank(grant) > rank(tool.ceiling)) {
        const parent = tool.ceilingBotName
        if (tool.ceiling === 'off') {
            return parent
                ? `${parent} does not have this tool. Give it to ${parent} first.`
                : 'This bot cannot be given this tool.'
        }
        return parent
            ? `${parent} has this tool set to ask. Raise it on ${parent} first.`
            : 'This bot cannot be given more than ask for this tool.'
    }
    if (grant === 'allow' && tool.alwaysAsks) return alwaysAsksAllow
    return null
}

export function refuseGrant(tool: CrewTool, grant: GrantWord): void {
    const problem = grantProblem(tool, grant)
    if (problem) throw new GrantProblem(problem)
}

export function spaceLevelProblem(policy: Policy, level: string): string | null {
    const choice = policy.levels.find((item) => item.value === level)
    if (!choice) return unknownSpaceLevel
    if (!choice.allowed) {
        return policy.floor ?? `This server does not let bots ask less than "${choice.title}".`
    }
    return null
}

export function refuseSpaceLevel(policy: Policy, level: string): void {
    const problem = spaceLevelProblem(policy, level)
    if (problem) throw new GrantProblem(problem)
}

export function readSavedApprovals(value: unknown): Policy {
    return readApprovals(value)
}

export const missingReviewHash = 'Read the current tool definition, then accept that snapshot.'
export const staleReview = 'This tool changed again while you were reading it. Read what it says now, then accept it.'
export const notWaitingReview = 'This tool is not waiting for review.'
export const builtinReview = 'A built-in tool has no changed definition to accept.'

export type ToolSnapshot = {
    serverHint?: Definition['serverHint']
    title: string | null
    description: string
    inputSchema: string
}

export type ListedTool = CrewTool & {
    connectionId: string | null
    definitionHash: string
    reviewed: ToolSnapshot | null
}

export type ToolReview = {
    serverHint?: Definition['serverHint']
    toolId: string
    connectionId: string
    name: string
    title: string
    description: string
    grant: string
    needsReview: boolean
    definitionHash: string
    reviewed: ToolSnapshot | null
    inputSchema: string | null
}

export class StaleToolReview extends GrantProblem {
    readonly status = 409
    readonly review: ToolReview

    constructor(review: ToolReview) {
        super(staleReview)
        this.name = 'StaleToolReview'
        this.review = review
    }
}

export function definitionHashOf(args: Record<string, unknown>): string {
    const value = args.definitionHash
    if (typeof value !== 'string' || !value.trim()) throw new GrantProblem(missingReviewHash)
    return value
}

export function connectionIdOf(args: Record<string, unknown>): string | null {
    const value = args.connection ?? args.connectionId
    if (value == null || value === '') return null
    return idOf(value, 'Choose a tool connection of this space.')
}

export function readListedTools(value: unknown): ListedTool[] {
    if (!Array.isArray(value)) throw unreadable('tools')
    return value.map(readListedTool)
}

export function readListedTool(value: unknown): ListedTool {
    const record = objectOf(value, 'tool')
    const tool = readBotTool(value)
    const listed: ListedTool = {
        ...tool,
        connectionId: optionalId(record.connectionId),
        definitionHash: typeof record.definitionHash === 'string' ? record.definitionHash : '',
        reviewed: record.reviewed == null ? null : readSnapshot(record.reviewed),
    }
    return listed
}

export function readConnectionTools(value: unknown): Array<{
    id: string
    title?: string
    definitionHash: string
    inputSchema: string | null
    reviewed: ToolSnapshot | null
    serverHint?: Definition['serverHint']
}> {
    if (!Array.isArray(value)) throw unreadable('tools')
    return value.map((item) => {
        const record = objectOf(item, 'tool')
        return {
            id: text(record, 'id'),
            title: record.title === null ? '' : typeof record.title === 'string' ? record.title : undefined,
            serverHint: serverHint(record.serverHint),
            definitionHash: typeof record.definitionHash === 'string' ? record.definitionHash : '',
            inputSchema: schemaText(record.inputSchema) || null,
            reviewed: record.reviewed == null ? null : readSnapshot(record.reviewed),
        }
    })
}

export function reviewOf(tool: ListedTool, inputSchema: string | null = null): ToolReview {
    if (!tool.connectionId) throw new GrantProblem(builtinReview)
    if (!tool.definitionHash) throw unreadable('definitionHash')
    return {
        toolId: tool.toolId,
        connectionId: tool.connectionId,
        name: tool.name,
        title: tool.title,
        description: tool.description,
        grant: tool.grant,
        needsReview: tool.needsReview,
        definitionHash: tool.definitionHash,
        reviewed: tool.reviewed,
        inputSchema,
    }
}

export function refuseReview(tool: ListedTool, shownHash: string, connectionId: string | null): ToolReview {
    const review = reviewOf(tool)
    if (connectionId && connectionId !== review.connectionId) {
        throw new GrantProblem('That tool belongs to another connection.')
    }
    if (!tool.needsReview) throw new GrantProblem(notWaitingReview)
    if (tool.definitionHash !== shownHash) throw new StaleToolReview(review)
    return review
}

function schemaText(value: unknown): string {
    if (typeof value === 'string') return value
    return value && typeof value === 'object' && !Array.isArray(value) ? JSON.stringify(value) : ''
}

function readSnapshot(value: unknown): ToolSnapshot {
    const record = objectOf(value, 'reviewed')
    return {
        title: typeof record.title === 'string' ? record.title : null,
        description: typeof record.description === 'string' ? record.description : '',
        inputSchema: schemaText(record.inputSchema),
        serverHint: serverHint(record.serverHint),
    }
}

function optionalId(value: unknown): string | null {
    if (value == null || value === '') return null
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable('connectionId')
    return value
}

function grantWord(record: Record<string, unknown>, field: string): GrantWord {
    const value = record[field]
    if (value === 'off' || value === 'ask' || value === 'allow') return value
    throw unreadable(field)
}

function rank(grant: string): number {
    const index = grantOrder.indexOf(grant as GrantWord)
    return index < 0 ? -1 : index
}

function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw new GrantProblem(missing)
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

function unreadable(field: string): GrantProblem {
    return new GrantProblem(`The server’s ${field} could not be read.`)
}
