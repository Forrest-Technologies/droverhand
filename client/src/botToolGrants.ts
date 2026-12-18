// Contract v1 tool grants and space approvals: project BotToolEntry into the Crew Tool shape,
// and refuse a grant or space level the parent ceiling, always-asks rule, or server floor forbids.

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
    connectionName?: string
    sensitivity: string
    state: string
    needsReview: boolean
    alwaysAsks: boolean
    setup?: string
}

export type ApprovalChoice = { level: string; locked: boolean }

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

export function readBotTools(value: unknown): CrewTool[] {
    if (!Array.isArray(value)) throw unreadable('tools')
    return value.map(readBotTool)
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
    if (typeof record.ceilingBotName === 'string' && record.ceilingBotName) tool.ceilingBotName = record.ceilingBotName
    if (typeof record.connectionName === 'string' && record.connectionName) tool.connectionName = record.connectionName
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
