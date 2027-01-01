// Contract v1 crew usage: project CrewUsage and BotRunsUsage into the Usage screen.
// Preserve the bot drill-down when an older server has no provider breakdown.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const periods = [
    { id: 'today', name: 'Today' },
    { id: '7d', name: 'Last 7 days' },
    { id: '30d', name: 'Last 30 days' },
] as const

/** Matches UsageService.CostliestRunCount: the most expensive runs the server lists. */
export const costliestRunLimit = 10

export class CrewUsageProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'CrewUsageProblem'
    }
}

export type UsageAmount = { cost: string; input: string; output: string; excluded?: string }
export type UsagePeriod = { id: string; name: string }
export type UsageTotal = {
    isYours?: boolean
    id: string
    name: string
    isRemoved: boolean
    depth: number
    model: string
    own: UsageAmount
    team?: UsageAmount
}
export type UsageRun = { id: string; threadId: string; at: string; place: string; own: UsageAmount }
export type CrewUsageView = {
    breakdown?: UsageBreakdown
    periods: UsagePeriod[]
    rows: (UsageTotal | UsageRun)[]
    unopened?: string
    empty?: boolean
    /** What a memory service spent through this space's connections. No bot has it. */
    memory?: UsageAmount
}

type Figure = {
    cost: number | null
    inputTokens: number
    outputTokens: number
    leavesOutUnpriced: boolean
    uncountedCurrencies: string | null
}

type Node = {
    botId: string
    botName: string
    model: string
    own: Figure
    withBeneath: Figure | null
    children: Node[]
    isRemoved: boolean
}

export function periodOf(args: Record<string, unknown>): string {
    const value = typeof args.period === 'string' && args.period ? args.period : '7d'
    if (value === 'today' || value === '7d' || value === '30d') return value
    throw new CrewUsageProblem('Choose today, 7d, or 30d as the period.')
}

export function zoneOf(args: Record<string, unknown>): string {
    if (typeof args.zone !== 'string' || !args.zone.trim()) {
        throw new CrewUsageProblem('Name the time zone the period is counted in, such as Europe/Berlin.')
    }
    return args.zone.trim()
}

export function botIdOf(args: Record<string, unknown>): string | undefined {
    if (args.bot == null || args.bot === '') return undefined
    if (typeof args.bot !== 'string' || !uuidPattern.test(args.bot) || args.bot === emptyId) {
        throw new CrewUsageProblem('Choose a bot of this space.')
    }
    return args.bot
}

export function usageQuery(period: string, zone: string): string {
    return `?period=${encodeURIComponent(period)}&zone=${encodeURIComponent(zone)}`
}

export function readCrewUsage(value: unknown, space?: string): CrewUsageView {
    const record = objectOf(value, 'usage')
    const currency = text(record, 'currency')
    if (!Array.isArray(record.crew)) throw unreadable('crew')
    const rows = flatten(record.crew.map(readNode), currency)
    for (const row of rows) if (row.id === space) row.isYours = true
    return {
        periods: [...periods],
        rows,
        ...(record.usageByModel == null ? {} : { breakdown: breakdown(record.usageByModel) }),
        empty: rows.length === 0,
        ...(record.memory == null ? {} : { memory: formatAmount(readFigure(record.memory), currency) }),
    }
}

export function readBotRunsUsage(value: unknown): CrewUsageView {
    const record = objectOf(value, 'runs')
    const currency = text(record, 'currency')
    if (!Array.isArray(record.runs)) throw unreadable('runs')
    const rows = record.runs.slice(0, costliestRunLimit).map((item) => readRun(item, currency))
    const view: CrewUsageView = {
        periods: [...periods],
        rows,
        empty: rows.length === 0,
    }
    if (record.unopened != null) view.unopened = unopenedWords(record.unopened, currency, rows.length > 0)
    return view
}

export function formatAmount(figure: Figure, currency: string): UsageAmount {
    const amount: UsageAmount = {
        cost: costWords(figure, currency),
        input: tokenWords(figure.inputTokens),
        output: tokenWords(figure.outputTokens),
    }
    const excluded = leftOut(figure)
    if (excluded) amount.excluded = excluded
    return amount
}

function flatten(nodes: Node[], currency: string, depth = 0): UsageTotal[] {
    const ordered = [...nodes].sort(compareNodes)
    const rows: UsageTotal[] = []
    for (const node of ordered) {
        const row: UsageTotal = {
            id: node.botId,
            name: node.botName,
            isRemoved: node.isRemoved,
            depth,
            model: node.model,
            own: formatAmount(node.own, currency),
        }
        if (node.withBeneath) row.team = formatAmount(node.withBeneath, currency)
        rows.push(row)
        rows.push(...flatten(node.children, currency, depth + 1))
    }
    return rows
}

function compareNodes(left: Node, right: Node): number {
    const cost = weight(right) - weight(left)
    if (cost !== 0) return cost
    const tokens = tokenWeight(right) - tokenWeight(left)
    if (tokens !== 0) return tokens
    return left.botName < right.botName ? -1 : left.botName > right.botName ? 1 : 0
}

function weight(node: Node): number {
    return (node.withBeneath ?? node.own).cost ?? -1
}

function tokenWeight(node: Node): number {
    const figure = node.withBeneath ?? node.own
    return figure.inputTokens + figure.outputTokens
}

function readNode(value: unknown): Node {
    const record = objectOf(value, 'bot')
    if (!Array.isArray(record.children)) throw unreadable('children')
    return {
        botId: idOf(record.botId, 'botId'),
        botName: text(record, 'botName'),
        model: typeof record.model === 'string' ? record.model : '',
        own: readFigure(record.own),
        withBeneath: record.withBeneath == null ? null : readFigure(record.withBeneath),
        children: record.children.map(readNode),
        isRemoved: record.isRemoved === true,
    }
}

function readRun(value: unknown, currency: string): UsageRun {
    const record = objectOf(value, 'run')
    if (typeof record.isMain !== 'boolean') throw unreadable('isMain')
    if (typeof record.at !== 'string' || !record.at) throw unreadable('at')
    return {
        id: idOf(record.runId, 'runId'),
        threadId: idOf(record.threadId, 'threadId'),
        at: record.at,
        place: record.isMain
            ? 'Main conversation'
            : typeof record.threadTitle === 'string' && record.threadTitle
              ? record.threadTitle
              : 'Side chat',
        own: formatAmount(readFigure(record.usage), currency),
    }
}

function readFigure(value: unknown): Figure {
    const record = objectOf(value, 'usage')
    return {
        cost: money(record.cost),
        inputTokens: count(record.inputTokens, 'inputTokens'),
        outputTokens: count(record.outputTokens, 'outputTokens'),
        leavesOutUnpriced: record.leavesOutUnpriced === true,
        uncountedCurrencies:
            typeof record.uncountedCurrencies === 'string' && record.uncountedCurrencies
                ? record.uncountedCurrencies
                : null,
    }
}

function unopenedWords(value: unknown, currency: string, afterListed: boolean): string {
    const record = objectOf(value, 'unopened')
    const n = count(record.count, 'count')
    const figure = formatFigure(readFigure(record.usage), currency)
    if (n === 1 && afterListed) return `One more run is in a conversation you cannot open: ${figure}.`
    if (n === 1) return `One run is in a conversation you cannot open: ${figure}.`
    if (afterListed) return `${n} more runs are in conversations you cannot open. Together: ${figure}.`
    return `${n} runs are in conversations you cannot open. Together: ${figure}.`
}

function formatFigure(figure: Figure, currency: string): string {
    return `${costWords(figure, currency)}, ${tokenWords(figure.inputTokens)} tokens in, ${tokenWords(figure.outputTokens)} out`
}

function costWords(figure: Figure, currency: string): string {
    if (figure.cost != null) return moneyWords(figure.cost, currency)
    if (!figure.leavesOutUnpriced && figure.uncountedCurrencies) return `priced in ${figure.uncountedCurrencies}`
    return moneyWords(null, currency)
}

export function moneyWords(cost: number | null, currency: string): string {
    if (cost == null) return 'price not known'
    if (cost <= -0.01) return `a credit of ${currency} ${grouped(-cost, 2)}`
    if (cost < 0) return `a credit under ${currency} 0.01`
    if (cost === 0) return `${currency} 0.00`
    if (cost < 0.01) return `under ${currency} 0.01`
    return `${currency} ${grouped(cost, 2)}`
}

function leftOut(figure: Figure): string | null {
    const missing: string[] = []
    if (figure.leavesOutUnpriced && figure.cost != null) {
        missing.push('Not counting models whose price is not known')
    }
    if (figure.uncountedCurrencies && figure.cost != null) {
        missing.push(`Not counting calls priced in ${figure.uncountedCurrencies}`)
    } else if (figure.uncountedCurrencies && figure.leavesOutUnpriced) {
        missing.push(`Some calls priced in ${figure.uncountedCurrencies}`)
    }
    return missing.length === 0 ? null : missing.join('. ')
}

export function tokenWords(value: number): string {
    return grouped(value, 0)
}

function grouped(value: number, digits: number): string {
    const [whole, fraction] = value.toFixed(digits).split('.')
    const sign = whole.startsWith('-') ? '-' : ''
    const digitsOnly = sign ? whole.slice(1) : whole
    const withCommas = digitsOnly.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
    return digits ? `${sign}${withCommas}.${fraction}` : `${sign}${withCommas}`
}

function money(value: unknown): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number' && Number.isFinite(value)) return value
    if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return Number(value)
    throw unreadable('cost')
}

function count(value: unknown, field: string): number {
    if (typeof value === 'number' && Number.isFinite(value)) return value
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    throw unreadable(field)
}

function idOf(value: unknown, field: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable(field)
    return value
}

function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function unreadable(field: string): CrewUsageProblem {
    return new CrewUsageProblem(`The server’s ${field} could not be read.`)
}

export type UsageStats = {
    calls: number
    unknown: number
    input: number
    output: number
    cached: number
    spend: Map<string, number>
    equivalent: Map<string, number>
    planCalls: number
}
export type ModelStats = { model: string; connection?: string; stats: UsageStats }
export type UsageGroup = {
    name: string
    stats: UsageStats
    models: Map<string, ModelStats>
}
export type UsageBreakdown = { total: UsageStats; providers: UsageGroup[] }

function blank(): UsageStats {
    return { calls: 0, unknown: 0, input: 0, output: 0, cached: 0, spend: new Map(), equivalent: new Map(), planCalls: 0 }
}

function breakdown(value: unknown): UsageBreakdown {
    if (!Array.isArray(value)) throw unreadable('usageByModel')
    const total = blank()
    const groups = new Map<string, UsageGroup>()
    for (const item of value) {
        const row = objectOf(item, 'usageByModel')
        const provider = text(row, 'provider')
        const model = text(row, 'model')
        const currency = text(row, 'currency')
        const included = row.included
        if (typeof included !== 'boolean') throw unreadable('included')
        const calls = count(row.calls, 'calls')
        const unknown = count(row.unpricedCalls, 'unpricedCalls')
        const input = count(row.inputTokens, 'inputTokens')
        const cached = count(row.cachedTokens, 'cachedTokens')
        const output = count(row.outputTokens, 'outputTokens')
        if (![calls, unknown, input, cached, output].every(n => Number.isSafeInteger(n) && n >= 0)
            || cached > input || unknown > calls) throw unreadable('usageByModel')
        const price = money(included ? row.wouldHaveCost : row.cost)
        const group = groups.get(provider) ?? { name: provider, stats: blank(), models: new Map<string, ModelStats>() }
        groups.set(provider, group)
        const connection = row.connection && row.connection !== provider ? text(row, 'connection') : undefined
        const key = JSON.stringify([connection, model])
        const detail = group.models.get(key) ?? { model, connection, stats: blank() }
        group.models.set(key, detail)
        for (const stats of [total, group.stats, detail.stats]) {
            stats.calls += calls
            stats.unknown += unknown
            stats.input += input
            stats.cached += cached
            stats.output += output
            if (included) stats.planCalls += calls
            const amounts = included ? stats.equivalent : stats.spend
            if (price !== null) amounts.set(currency, (amounts.get(currency) ?? 0) + price)
        }
    }
    const providers = [...groups.values()].sort((a, b) => b.stats.calls - a.stats.calls)
    return { total, providers }
}

export function cacheShare({ input, cached }: UsageStats) {
    if (!input) return undefined
    const percent = cached / input * 100
    const label = percent > 0 && percent < 0.1 ? '<0.1' : cached < input && percent > 99.9 ? '>99.9' : String(Number(percent.toFixed(1)))
    return { percent, label: label + '% cache hit rate', hits: tokenWords(cached), misses: tokenWords(input - cached) }
}

export function costLines(stats: UsageStats) {
    const format = (amounts: Map<string, number>) =>
        [...amounts].map(([currency, value]) => moneyWords(value, currency)).join(', ') || 'Price not known'
    const lines = []
    if (stats.planCalls < stats.calls) lines.push({ label: 'Estimated cost', amount: format(stats.spend) })
    if (stats.planCalls) lines.push({ label: 'Would have cost', amount: format(stats.equivalent) })
    return lines
}

export type QuotaWindow = {
    label: string
    checkedAt: number
    resetsAt?: number
    percent?: number
    remaining?: number
    maximum?: number
}

export type ProviderLimits = {
    id: string
    provider: string
    connection: string
    personal: boolean
    model?: string
    refresh: 'live' | 'partial' | 'runs' | 'unavailable'
    windows: QuotaWindow[]
}

function readWindow(value: unknown): QuotaWindow {
    const row = objectOf(value, 'window')
    const checkedAt = Date.parse(text(row, 'checkedAt'))
    const resetsAt = row.resetsAt == null ? undefined : Date.parse(text(row, 'resetsAt'))
    const percent = row.remainingPercent == null ? undefined : count(row.remainingPercent, 'remainingPercent')
    const remaining = row.remaining == null ? undefined : count(row.remaining, 'remaining')
    const maximum = row.maximum == null ? undefined : count(row.maximum, 'maximum')
    if (!Number.isFinite(checkedAt) || (resetsAt !== undefined && !Number.isFinite(resetsAt))
        || (percent === undefined ? resetsAt === undefined : percent < 0 || percent > 100)
        || ((remaining !== undefined || maximum !== undefined) && (
            remaining === undefined || maximum === undefined || !Number.isSafeInteger(remaining)
            || !Number.isSafeInteger(maximum) || maximum <= 0 || remaining < 0 || remaining > maximum
        ))) throw unreadable('window')
    return { label: text(row, 'label'), checkedAt, resetsAt, percent, remaining, maximum }
}

export function readProviderLimits(value: unknown): ProviderLimits[] {
    if (!Array.isArray(value)) throw unreadable('limits')
    return value.map(item => {
        const row = objectOf(item, 'limits')
        const refresh = row.refresh ?? 'runs'
        if (refresh !== 'live' && refresh !== 'partial' && refresh !== 'runs' && refresh !== 'unavailable') throw unreadable('limits')
        if (typeof row.personal !== 'boolean' || !Array.isArray(row.windows)) throw unreadable('limits')
        return {
            id: idOf(row.id, 'id'), provider: text(row, 'provider'), connection: text(row, 'connection'),
            personal: row.personal, model: row.model == null ? undefined : text(row, 'model'),
            refresh, windows: row.windows.map(readWindow),
        }
    })
}

function duration(ms: number) {
    const seconds = Math.ceil(ms / 1000)
    if (seconds < 60) return seconds + 's'
    const minutes = Math.floor(seconds / 60)
    if (minutes < 60) return minutes + 'm ' + seconds % 60 + 's'
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return hours + 'h ' + minutes % 60 + 'm'
    return Math.floor(hours / 24) + 'd ' + hours % 24 + 'h'
}

export function limitWords(window: QuotaWindow, now: number, personal: boolean) {
    const { resetsAt, percent, checkedAt, remaining, maximum } = window
    const expired = resetsAt !== undefined && now >= resetsAt
    const age = Math.max(0, now - checkedAt)
    const stale = age >= (personal ? 15 : 1) * 60_000
    const checked = age < 60_000 ? 'Checked just now' : 'Checked ' + new Date(checkedAt).toLocaleString()
    const reset = expired ? 'Reset time passed' : resetsAt === undefined ? 'Reset time unavailable'
        : 'Resets in ' + duration(resetsAt - now)
    const value = percent === undefined || expired ? undefined
        : percent > 0 && percent < 0.1 ? '<0.1'
        : percent < 100 && percent > 99.9 ? '>99.9' : String(Number(percent.toFixed(1)))
    const left = value === undefined ? undefined : value + (stale ? '% left at last check' : '% left')
    const amount = expired || remaining === undefined || maximum === undefined ? undefined
        : tokenWords(remaining) + ' of ' + tokenWords(maximum)
    return { checked, reset, left, amount }
}
