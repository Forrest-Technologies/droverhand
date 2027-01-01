// Contract v1 initiative and plan: what the signed-in person lets their bots do unasked, the one bot
// that leads, and the plan their bots keep with them. All of it is the person's own in this space.
//
// Only the contract's fields are projected.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const clockPattern = /^([01]\d|2[0-3]):[0-5]\d$/
const momentPattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/

export const initiativeLevels = ['off', 'suggest', 'draft', 'act'] as const
export const initiativeSources = ['conversations', 'notes', 'tool_reads', 'change_feeds'] as const
export const afterUntrustedChoices = ['ask', 'allow'] as const
export const dreamApplyChoices = ['review', 'auto'] as const
export const botPlanLists = ['goals', 'upcoming', 'loops', 'ideas'] as const

export type InitiativeLevel = (typeof initiativeLevels)[number]
export type InitiativeSource = (typeof initiativeSources)[number]
export type BotPlanList = (typeof botPlanLists)[number]

export type QuietHours = { start: string; end: string; timeZone: string }
/** One limit at most: cost or tokens. Both null means the person chose no limit. */
export type DailyBudget = { cost: number | null; tokens: number | null }
/** What the person's bots used today on their own. Chat and routines are not in it. */
export type InitiativeSpend = {
    cost: number
    currency: string
    /** Subtotals when today's charges used more than one currency. */
    costByCurrency?: Record<string, number>
    tokens: number
    /** A call that costs money had no price, which uses up a limit in cost. */
    unpriced: boolean
    /** A call went through a plan or the person's own server, which counts as nothing. */
    zeroCost: boolean
}
export type InitiativeKinds = { morningBrief: boolean; headsUp: boolean; readyDraft: boolean; morningOnly?: boolean }
export type ChangeFeed = { toolId: string; name: string; connection: string; selected: boolean }

export type BotPlanEntry = {
    id: string
    list: BotPlanList
    text: string
    due: string | null
    source: string
    sourceRef: string | null
    updatedAt: string
}

/** The fields SetBotInitiative replaces. */
export type InitiativeSettings = {
    level: InitiativeLevel
    sources: InitiativeSource[]
    quietHours: QuietHours
    briefTime: string
    dailyBudget: DailyBudget
    actAfterUntrusted: (typeof afterUntrustedChoices)[number]
    mutedTopics: string[]
    kinds: InitiativeKinds
    dreamApply: (typeof dreamApplyChoices)[number]
}

/** The one bot that thinks ahead for the person, or null when no bot does. */
export type InitiativeLead = { botId: string; name: string }

/** The person's calendar or mail, which the lead looks at for changes until they stop it. */
export const watchedKinds = ['calendar', 'mail'] as const
export type WatchedKind = (typeof watchedKinds)[number]
export type WatchedSource = { kind: WatchedKind; on: boolean }

export type BotInitiative = InitiativeSettings & {
    watched: WatchedSource[]
    lead: InitiativeLead | null
    botAllowed: boolean
    deploymentAllowed: boolean
    changeFeeds: ChangeFeed[]
    spend: InitiativeSpend
    /** When a budget pause ends, or null while background work can continue. */
    limitedUntil: string | null
    budgetStopReason?: 'limit' | 'currency_mismatch'
    plan: BotPlanEntry[]
    pausedUntil: string | null
    nextCheckAt: string | null
    nextBriefAt: string | null
    lastPassAt: string | null
    lastBriefAt: string | null
    lastBriefSent: boolean | null
}

/** Only what the person touched. Quiet hours and kinds merge by field, everything else replaces. */
export type InitiativeChanges = Partial<
    Omit<InitiativeSettings, 'quietHours' | 'kinds'> & {
        quietHours: Partial<QuietHours>
        kinds: Partial<InitiativeKinds>
        changeFeeds: string[]
    }
>

export type InitiativeBody = InitiativeSettings & { changeFeeds: string[] }
export type AddPlanBody = { list: BotPlanList; text: string; due?: string }
export type ChangePlanBody = AddPlanBody & { clearDue?: boolean }
export type PlanEdit = { list?: BotPlanList; text?: string; due?: string | null }

export class BotInitiativeProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'BotInitiativeProblem'
    }
}

export function initiativeBotIdOf(args: Record<string, unknown>): string {
    if (!isId(args.bot)) throw new BotInitiativeProblem('Choose a bot of this space.')
    return args.bot
}

export function planEntryIdOf(args: Record<string, unknown>): string {
    if (!isId(args.entryId)) throw new BotInitiativeProblem('Choose a plan entry.')
    return args.entryId
}

/** The device's zone. Without it the server would write new quiet hours in UTC. */
export function timeZoneOf(args: Record<string, unknown>): string {
    return argText(args.timeZone, 'Send this device’s time zone.')
}

export function watchedOf(args: Record<string, unknown>): WatchedSource {
    const kind = watchedKinds.find((name) => name === args.kind)
    if (!kind || typeof args.on !== 'boolean') {
        throw new BotInitiativeProblem('Choose your calendar or mail, and whether to check it.')
    }
    return { kind, on: args.on }
}

export function pausedOf(args: Record<string, unknown>): boolean {
    if (typeof args.paused !== 'boolean') {
        throw new BotInitiativeProblem('Choose whether initiative is paused.')
    }
    return args.paused
}

export function requireInitiativeConfirmed(args: Record<string, unknown>, missing: string): void {
    if (args.confirmed !== true) throw new BotInitiativeProblem(missing)
}

export function initiativeChangesOf(args: Record<string, unknown>): InitiativeChanges {
    const changes = argObject(args.changes)
    const out: InitiativeChanges = {}
    for (const [key, value] of Object.entries(changes)) {
        if (value === undefined) continue
        if (key === 'level') out.level = argChoice(value, initiativeLevels)
        else if (key === 'sources') out.sources = argList(value, (item) => argChoice(item, initiativeSources))
        else if (key === 'quietHours') out.quietHours = quietChangesOf(value)
        else if (key === 'briefTime') out.briefTime = argClock(value)
        else if (key === 'dailyBudget') out.dailyBudget = budgetChangeOf(value)
        else if (key === 'actAfterUntrusted') out.actAfterUntrusted = argChoice(value, afterUntrustedChoices)
        else if (key === 'mutedTopics') out.mutedTopics = argList(value, (item) => argText(item))
        else if (key === 'kinds') out.kinds = kindChangesOf(value)
        else if (key === 'dreamApply') out.dreamApply = argChoice(value, dreamApplyChoices)
        else if (key === 'changeFeeds') out.changeFeeds = argList(value, argId)
        else throw invalidChange()
    }
    if (Object.keys(out).length === 0) throw new BotInitiativeProblem('Choose something to change.')
    return out
}

/** A removed change feed cannot be chosen again here: the server lists only the chosen ones. */
export function dropsChangeFeed(current: BotInitiative, changes: InitiativeChanges): boolean {
    const next = changes.changeFeeds
    return next !== undefined && selectedFeeds(current).some((id) => !next.includes(id))
}

/** The server replaces every setting, so untouched ones are copied from the fresh read. */
export function initiativeBodyOf(current: BotInitiative, changes: InitiativeChanges): InitiativeBody {
    return {
        level: changes.level ?? current.level,
        sources: changes.sources ?? current.sources,
        quietHours: { ...current.quietHours, ...changes.quietHours },
        briefTime: changes.briefTime ?? current.briefTime,
        dailyBudget: changes.dailyBudget ?? current.dailyBudget,
        actAfterUntrusted: changes.actAfterUntrusted ?? current.actAfterUntrusted,
        mutedTopics: changes.mutedTopics ?? current.mutedTopics,
        kinds: { ...current.kinds, ...changes.kinds },
        dreamApply: changes.dreamApply ?? current.dreamApply,
        changeFeeds: changes.changeFeeds ?? selectedFeeds(current),
    }
}

export function addPlanBodyOf(args: Record<string, unknown>): AddPlanBody {
    const body: AddPlanBody = {
        list: argChoice(args.list, botPlanLists, 'Choose goals, upcoming, loops, or ideas.'),
        text: argText(args.text, 'Write the plan entry first.'),
    }
    if (args.due !== undefined && args.due !== null) body.due = argMoment(args.due)
    return body
}

export function planEditOf(args: Record<string, unknown>): PlanEdit {
    const edit: PlanEdit = {}
    if (args.list !== undefined) {
        edit.list = argChoice(args.list, botPlanLists, 'Choose goals, upcoming, loops, or ideas.')
    }
    if (args.text !== undefined) edit.text = argText(args.text, 'Write the plan entry first.')
    if (args.due !== undefined) edit.due = args.due === null ? null : argMoment(args.due)
    if (Object.keys(edit).length === 0) throw new BotInitiativeProblem('Choose something to change.')
    return edit
}

/** The server keeps an omitted due date, so it is sent only when the person changed it. */
export function changePlanBodyOf(current: BotPlanEntry, edit: PlanEdit): ChangePlanBody {
    const body: ChangePlanBody = { list: edit.list ?? current.list, text: edit.text ?? current.text }
    if (edit.due === null) body.clearDue = true
    else if (edit.due !== undefined) body.due = edit.due
    return body
}

export function readBotInitiative(value: unknown): BotInitiative {
    const record = objectOf(value, 'initiative settings')
    const quiet = objectOf(record.quietHours, 'quiet hours')
    const budget = objectOf(record.dailyBudget, 'daily budget')
    const kinds = objectOf(record.kinds, 'initiative kinds')
    const { budgetStopReason } = record
    return {
        lead: readLead(record.lead),
        watched: readWatched(record.watched),
        botAllowed: flagOf(record.botAllowed, 'bot permission'),
        deploymentAllowed: flagOf(record.deploymentAllowed, 'server permission'),
        level: choiceOf(record.level, initiativeLevels, 'initiative level'),
        sources: listOf(record.sources, 'sources').map((item) => choiceOf(item, initiativeSources, 'sources')),
        quietHours: {
            start: textOf(quiet.start, 'quiet hours'),
            end: textOf(quiet.end, 'quiet hours'),
            timeZone: textOf(quiet.timeZone, 'quiet hours'),
        },
        briefTime: textOf(record.briefTime, 'brief time'),
        dailyBudget: {
            cost: optionalNumber(budget.cost, 'daily budget'),
            tokens: optionalNumber(budget.tokens, 'daily budget'),
        },
        actAfterUntrusted: choiceOf(record.actAfterUntrusted, afterUntrustedChoices, 'approval choice'),
        mutedTopics: listOf(record.mutedTopics, 'muted topics').map((item) => textOf(item, 'muted topics')),
        kinds: {
            morningBrief: flagOf(kinds.morningBrief, 'initiative kinds'),
            headsUp: flagOf(kinds.headsUp, 'initiative kinds'),
            readyDraft: flagOf(kinds.readyDraft, 'initiative kinds'),
            ...(kinds.morningOnly === undefined ? {} : { morningOnly: flagOf(kinds.morningOnly, 'initiative kinds') }),
        },
        dreamApply: choiceOf(record.dreamApply, dreamApplyChoices, 'memory review choice'),
        changeFeeds: listOf(record.changeFeeds ?? [], 'change feeds').map(readChangeFeed),
        spend: readSpend(record.spend),
        limitedUntil: flagOf(record.budgetSpent, 'daily budget')
            ? optionalText(record.budgetResetsAt, 'daily budget')
            : null,
        ...(budgetStopReason === 'limit' || budgetStopReason === 'currency_mismatch' ? { budgetStopReason } : {}),
        plan: readBotPlan(record.plan),
        pausedUntil: optionalText(record.pausedUntil, 'pause time'),
        nextCheckAt: optionalText(record.nextCheckAt, 'next check time'),
        nextBriefAt: optionalText(record.nextBriefAt, 'next brief time'),
        lastPassAt: optionalText(record.lastPassAt, 'last pass time'),
        lastBriefAt: optionalText(record.lastBriefAt, 'last brief time'),
        lastBriefSent:
            record.lastBriefSent === undefined || record.lastBriefSent === null
                ? null
                : flagOf(record.lastBriefSent, 'last brief state'),
    }
}

function readSpend(value: unknown): InitiativeSpend {
    const record = objectOf(value, 'spend')
    const amount = (item: unknown) => optionalNumber(item, 'spend') ?? 0
    const costByCurrency = readCostByCurrency(record.costByCurrency)
    return {
        cost: amount(record.cost),
        currency: textOf(record.currency, 'spend'),
        ...(costByCurrency ? { costByCurrency } : {}),
        tokens: amount(record.inputTokens) + amount(record.outputTokens),
        unpriced: flagOf(record.hasUnpricedCalls, 'spend'),
        zeroCost: flagOf(record.hasZeroCostCalls ?? false, 'spend'),
    }
}

function readCostByCurrency(value: unknown): Record<string, number> | undefined {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
    const subtotals = Object.entries(value)
    if (subtotals.length === 0) return undefined

    const costs: Record<string, number> = {}
    for (const [currency, amount] of subtotals) {
        const cost = finiteNumber(amount)
        if (!/^[A-Za-z]{3}$/.test(currency) || cost === null) return undefined
        costs[currency] = cost
    }
    return costs
}

/** An older server sends none, and a kind this version cannot name is left out. */
export function readWatched(value: unknown): WatchedSource[] {
    return listOf(value ?? [], 'watched sources').flatMap((item) => {
        const record = objectOf(item, 'watched source')
        const kind = watchedKinds.find((name) => name === record.kind)
        return kind ? [{ kind, on: flagOf(record.on, 'watched source') }] : []
    })
}

function readLead(value: unknown): InitiativeLead | null {
    if (value === undefined || value === null) return null
    const record = objectOf(value, 'lead')
    if (!isId(record.botId)) throw unreadable('lead')
    return { botId: record.botId, name: textOf(record.name, 'lead') }
}

export function readBotPlan(value: unknown): BotPlanEntry[] {
    return listOf(value, 'plan').map(readBotPlanEntry)
}

export function readBotPlanEntry(value: unknown): BotPlanEntry {
    const record = objectOf(value, 'plan entry')
    if (!isId(record.id)) throw unreadable('plan entry')
    return {
        id: record.id,
        list: choiceOf(record.list, botPlanLists, 'plan list'),
        text: textOf(record.text, 'plan entry'),
        due: optionalText(record.due, 'due date'),
        source: textOf(record.source, 'plan entry source'),
        sourceRef: optionalText(record.sourceRef, 'plan entry source'),
        updatedAt: textOf(record.updatedAt, 'plan entry time'),
    }
}

function readChangeFeed(value: unknown): ChangeFeed {
    const record = objectOf(value, 'change feeds')
    if (!isId(record.toolId) || typeof record.name !== 'string' || typeof record.connection !== 'string') {
        throw unreadable('change feeds')
    }
    return {
        toolId: record.toolId,
        name: record.name,
        connection: record.connection,
        selected: flagOf(record.selected, 'change feeds'),
    }
}

function selectedFeeds(current: BotInitiative): string[] {
    return current.changeFeeds.filter((feed) => feed.selected).map((feed) => feed.toolId)
}

function quietChangesOf(value: unknown): Partial<QuietHours> {
    const out: Partial<QuietHours> = {}
    for (const [key, item] of Object.entries(argObject(value))) {
        if (key === 'start' || key === 'end') out[key] = argClock(item)
        else if (key === 'timeZone') out.timeZone = argText(item)
        else throw invalidChange()
    }
    return out
}

function kindChangesOf(value: unknown): Partial<InitiativeKinds> {
    const out: Partial<InitiativeKinds> = {}
    for (const [key, item] of Object.entries(argObject(value))) {
        if (key !== 'morningBrief' && key !== 'headsUp' && key !== 'readyDraft' && key !== 'morningOnly') throw invalidChange()
        if (typeof item !== 'boolean') throw invalidChange()
        out[key] = item
    }
    return out
}

function budgetChangeOf(value: unknown): DailyBudget {
    const { cost = null, tokens = null, ...unknown } = argObject(value)
    const amount = (item: unknown): number | null => {
        if (item === null) return null
        if (typeof item !== 'number' || !Number.isFinite(item)) throw invalidChange()
        return item
    }
    if (Object.keys(unknown).length > 0) throw invalidChange()
    return { cost: amount(cost), tokens: amount(tokens) }
}

function invalidChange(): BotInitiativeProblem {
    return new BotInitiativeProblem('Choose valid initiative settings.')
}

function argObject(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw invalidChange()
    return value as Record<string, unknown>
}

function argList<T>(value: unknown, item: (entry: unknown) => T): T[] {
    if (!Array.isArray(value)) throw invalidChange()
    return value.map(item)
}

function argChoice<T extends string>(value: unknown, choices: readonly T[], message?: string): T {
    const found = choices.find((choice) => choice === value)
    if (found === undefined) throw message ? new BotInitiativeProblem(message) : invalidChange()
    return found
}

function argText(value: unknown, message?: string): string {
    if (typeof value !== 'string' || !value.trim()) {
        throw message ? new BotInitiativeProblem(message) : invalidChange()
    }
    return value
}

function argClock(value: unknown): string {
    if (typeof value !== 'string' || !clockPattern.test(value)) {
        throw new BotInitiativeProblem('Write times as hours and minutes, such as 08:00.')
    }
    return value
}

function argMoment(value: unknown): string {
    if (typeof value !== 'string' || !momentPattern.test(value) || Number.isNaN(Date.parse(value))) {
        throw new BotInitiativeProblem('Choose a due date and time.')
    }
    return value
}

function argId(value: unknown): string {
    if (!isId(value)) throw invalidChange()
    return value
}

function isId(value: unknown): value is string {
    return typeof value === 'string' && uuidPattern.test(value) && value !== emptyId
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function listOf(value: unknown, field: string): unknown[] {
    if (!Array.isArray(value)) throw unreadable(field)
    return value
}

function textOf(value: unknown, field: string): string {
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function optionalText(value: unknown, field: string): string | null {
    return value === null || value === undefined ? null : textOf(value, field)
}

// The contract allows a number as itself or as its digits.
function optionalNumber(value: unknown, field: string): number | null {
    if (value === null || value === undefined) return null
    const number = finiteNumber(value)
    if (number === null) throw unreadable(field)
    return number
}

function finiteNumber(value: unknown): number | null {
    const number = typeof value === 'string' && value.trim() ? Number(value) : value
    return typeof number === 'number' && Number.isFinite(number) ? number : null
}

function flagOf(value: unknown, field: string): boolean {
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function choiceOf<T extends string>(value: unknown, choices: readonly T[], field: string): T {
    const found = choices.find((choice) => choice === value)
    if (found === undefined) throw unreadable(field)
    return found
}

function unreadable(field: string): BotInitiativeProblem {
    return new BotInitiativeProblem(`The server’s ${field} could not be read.`)
}
