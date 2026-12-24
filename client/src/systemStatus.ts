// Contract v1 system.status projections and validators for GetStatus (GET /api/status)
// and GetSpaceStatus (GET /api/spaces/{spaceId}/status).
//
// Every response is copied field by field, rejects secret-like wire keys, and refuses
// server-area rows whenever serverRowsShown is false. Target origin overrides are refused
// so status calls stay strictly on the signed-in server.

import { parseOrigin } from './origin.ts'

export const statusRowAreas = ['server', 'space'] as const
export type StatusRowArea = (typeof statusRowAreas)[number]

export const statusRowStates = ['ok', 'warning', 'problem', 'off'] as const
export type StatusRowState = (typeof statusRowStates)[number]

export class SystemStatusProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'SystemStatusProblem'
    }
}

/** One deployment policy rule entry from PolicyStatus (GET /api/status). */
export type PolicyRuleStatus = {
    rule: string
    setting: string
    isEnforced: boolean
    enforcedBy: string
}

/** Safe projection of PolicyStatus (GET /api/status). */
export type PolicyStatus = {
    preset: string
    rules: PolicyRuleStatus[]
}

/** One status row from StatusReport (GET /api/spaces/{spaceId}/status). */
export type StatusRow = {
    area: StatusRowArea
    name: string
    state: StatusRowState
    summary: string
    checkedAt: string | null
    guide?: 'search-by-meaning'
}

/** Safe projection of StatusReport (GET /api/spaces/{spaceId}/status). */
export type StatusReport = {
    serverRowsShown: boolean
    rows: StatusRow[]
}

export type PolicyStatusArgs = {
    account: string
    space?: string
    origin?: string
}

export type SpaceStatusArgs = {
    account: string
    space: string
    origin?: string
}

const maxSpaceIdLength = 128
const maxRulesCount = 1000
const maxStatusRowsCount = 1000
const controlPattern = /\p{Cc}/u
const whitespaceOrControl = /\s|\p{Cc}/u
const disallowedIdChar = /[/?#%\\]/
const isoDateTimePattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$/
const secretField = /(key|secret|token|password|credential|authorization|cookie|bearer)/i

const statusRowAreaSet = new Set<string>(statusRowAreas)
const statusRowStateSet = new Set<string>(statusRowStates)

/**
 * Ensures callers cannot redirect status reads to another origin or supply an alternate server.
 * When an optional `origin` guard is provided, it must parse cleanly and match `activeOrigin`.
 */
export function validateStatusTargetArgs(
    args: Record<string, unknown>,
    activeOrigin: string | null,
): void {
    if (args.server !== undefined || args.address !== undefined) {
        throw new SystemStatusProblem('Status requests stay on the signed-in server.')
    }
    if (args.origin === undefined) return
    if (typeof args.origin !== 'string') {
        throw new Error('The server changed before the request was sent.')
    }
    let expected: string
    try {
        expected = parseOrigin(args.origin)
    } catch {
        throw new Error('The server changed before the request was sent.')
    }
    if (!activeOrigin || expected !== activeOrigin) {
        throw new Error('The server changed before the request was sent.')
    }
}

export function spaceIdOf(value: unknown): string {
    if (typeof value !== 'string' || !value.trim()) {
        throw new Error('Choose a space first.')
    }
    if (
        value !== value.trim() ||
        value.length > maxSpaceIdLength ||
        value === '.' ||
        value === '..' ||
        whitespaceOrControl.test(value) ||
        disallowedIdChar.test(value) ||
        hasLoneSurrogate(value)
    ) {
        throw new SystemStatusProblem('Choose a valid space.')
    }
    return value
}

export function readPolicyStatus(value: unknown): PolicyStatus {
    const record = objectOf(value, 'policy status')
    rejectSecretFields(record, 'policy status')
    const preset = requiredSingleLineText(record, 'preset', 'policy status')
    const rawRules = record.rules
    if (!Array.isArray(rawRules) || rawRules.length > maxRulesCount) {
        throw unreadable('policy status rules')
    }
    const seen = new Set<string>()
    const rules: PolicyRuleStatus[] = rawRules.map((item) => {
        const projected = readPolicyRuleStatus(item)
        if (seen.has(projected.rule)) throw unreadable('policy status rules')
        seen.add(projected.rule)
        return projected
    })
    return { preset, rules }
}

export function readStatusReport(value: unknown): StatusReport {
    const record = objectOf(value, 'status report')
    rejectSecretFields(record, 'status report')
    const serverRowsShown = record.serverRowsShown
    if (typeof serverRowsShown !== 'boolean') {
        throw unreadable('status report serverRowsShown')
    }
    const rawRows = record.rows
    if (!Array.isArray(rawRows) || rawRows.length > maxStatusRowsCount) {
        throw unreadable('status report rows')
    }
    const rows: StatusRow[] = rawRows.map((item) => {
        const row = readStatusRow(item)
        // Never pass through server rows when the report states they are hidden.
        if (!serverRowsShown && row.area === 'server') {
            throw unreadable('status report')
        }
        return row
    })
    return { serverRowsShown, rows }
}

function readPolicyRuleStatus(value: unknown): PolicyRuleStatus {
    const record = objectOf(value, 'policy rule')
    rejectSecretFields(record, 'policy rule')
    const rule = requiredSingleLineText(record, 'rule', 'policy rule')
    const setting = requiredText(record, 'setting', 'policy rule')
    const isEnforced = record.isEnforced
    if (typeof isEnforced !== 'boolean') throw unreadable('policy rule isEnforced')
    const enforcedBy = requiredText(record, 'enforcedBy', 'policy rule')
    return { rule, setting, isEnforced, enforcedBy }
}

function readStatusRow(value: unknown): StatusRow {
    const record = objectOf(value, 'status row')
    rejectSecretFields(record, 'status row')
    const area = requiredSingleLineText(record, 'area', 'status row')
    if (!statusRowAreaSet.has(area)) throw unreadable('status row area')
    const name = requiredText(record, 'name', 'status row')
    const state = requiredSingleLineText(record, 'state', 'status row')
    if (!statusRowStateSet.has(state)) throw unreadable('status row state')
    const summary = requiredText(record, 'summary', 'status row')
    const checkedAt = nullableDateTime(record, 'checkedAt', 'status row checkedAt')
    return {
        area: area as StatusRowArea,
        name,
        state: state as StatusRowState,
        summary,
        checkedAt,
        ...(record.guide === 'search-by-meaning' ? { guide: record.guide } : {}),
    }
}

function rejectSecretFields(record: Record<string, unknown>, what: string): void {
    for (const name of Object.keys(record)) {
        if (secretField.test(name)) throw unreadable(what)
    }
}

function objectOf(value: unknown, what: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(what)
    return value as Record<string, unknown>
}

function requiredSingleLineText(record: Record<string, unknown>, name: string, what: string): string {
    const value = requiredText(record, name, what)
    if (controlPattern.test(value)) throw unreadable(`${what} ${name}`)
    return value
}

function requiredText(record: Record<string, unknown>, name: string, what: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value.trim() || hasLoneSurrogate(value)) {
        throw unreadable(`${what} ${name}`)
    }
    return value
}

function nullableDateTime(record: Record<string, unknown>, name: string, what: string): string | null {
    if (!(name in record)) throw unreadable(what)
    const value = record[name]
    if (value === null) return null
    if (
        typeof value !== 'string' ||
        !isoDateTimePattern.test(value) ||
        !Number.isFinite(Date.parse(value))
    ) {
        throw unreadable(what)
    }
    return value
}

function hasLoneSurrogate(value: string): boolean {
    for (let i = 0; i < value.length; i += 1) {
        const code = value.charCodeAt(i)
        if (code >= 0xd800 && code <= 0xdbff) {
            const next = i + 1 < value.length ? value.charCodeAt(i + 1) : 0
            if (next < 0xdc00 || next > 0xdfff) return true
            i += 1
        } else if (code >= 0xdc00 && code <= 0xdfff) {
            return true
        }
    }
    return false
}

function unreadable(field: string): SystemStatusProblem {
    return new SystemStatusProblem(`The server’s ${field} could not be read.`)
}
