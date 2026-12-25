import { workTarget, type Work } from './richHistory.ts'
// Contract v1 run detail: waiting calls, approval decisions, tool activity, and the run
// journal. Screens already read these shapes. Wire payloads stay in this module.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const runStatuses = new Set(['queued', 'running', 'waiting', 'completed', 'failed', 'cancelled'])
const startedKinds = new Set(['message', 'schedule', 'delegation', 'initiative'])
const waitingKinds = new Set(['approval', 'takeover', 'secret'])
const openToolStates = new Set(['requested', 'awaiting_approval', 'approved', 'running'])
const terminalRun = new Set(['completed', 'failed', 'cancelled'])

export class RunDetailProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'RunDetailProblem'
    }
}

export type RunProblem = { kind: string; message: string }

export type RunSummaryView = {
    id: string
    threadId: string
    botId: string
    rootRunId: string
    status: string
    statusReason?: string
    error?: RunProblem
    attempt: number
    startedAt?: string
    finishedAt?: string
}

export type RunRowView = {
    id: string
    threadId: string
    botId: string
    botName: string
    status: string
    statusReason?: string
    error?: RunProblem
    started: string
    asked?: string
    startedAt?: string
    finishedAt?: string
    waitingForCaller: boolean
}

export type RunPageView = { runs: RunRowView[]; next?: string }

export type WaitingCallView = {
    id: string
    runId: string
    rootRunId: string
    threadId: string
    botId: string
    botName: string
    toolName: string
    toolTitle?: string
    arguments: string
    kind: string
    since?: string
}

export type WaitingPageView = { calls: WaitingCallView[]; next?: string }

export type UsageTotalsView = {
    cost?: number | null
    inputTokens: number
    outputTokens: number
    cachedTokens: number
    leavesOutUnpriced?: boolean
    uncountedCurrencies?: string
}

export type RunUsageView = {
    currency: string
    own: UsageTotalsView
    tree?: UsageTotalsView
    modelOutputRate?: number
}

export type ActivityToolView = {
    target?: Work
    toolCallId: string
    toolName: string
    title: string
    state: string
    preview?: string
    output?: string
    arguments?: string
    effect?: string
    approvedByPerson: boolean
    isError: boolean
    durationMs: number
    depth: number
    outcome?: string
}

type ToolNode = {
    target?: Work
    toolCallId: string
    toolName: string
    title: string
    arguments: string
    effect: string
    state: string
    approvedByPerson: boolean
    isError: boolean
    preview: string
    durationMs: number
    output: string
    outcome?: string
    child?: RunNode
}

type RunNode = {
    runId: string
    status: string
    lastSeq: number
    tools: ToolNode[]
}

type StoredEvent = {
    seq: number
    runId: string
    type: string
    data: Record<string, unknown>
}

export function runIdOf(args: Record<string, unknown>, missing = 'Choose a run first.'): string {
    return idOf(args.run, missing)
}

export function threadIdOf(args: Record<string, unknown>): string {
    return idOf(args.thread, 'Choose a conversation first.')
}

export function callIdOf(args: Record<string, unknown>): string {
    return idOf(args.call, 'Choose a tool call first.')
}

type ToolDecision = { approved: boolean; reason?: string; approveFor15Minutes?: true; always?: true }

export function decisionOf(args: Record<string, unknown>): ToolDecision {
    if (typeof args.approve !== 'boolean') throw new RunDetailProblem('Approve or deny this call.')
    const decision: ToolDecision = { approved: args.approve }
    if (args.approve && args.always === true) decision.always = true
    if (args.approve && args.approveFor15Minutes === true) decision.approveFor15Minutes = true
    if (typeof args.reason === 'string' && args.reason.trim()) decision.reason = args.reason
    return decision
}

export function waitingQuery(args: Record<string, unknown>): string {
    const after = optionalText(args.after)
    return after ? `?after=${encodeURIComponent(after)}` : ''
}

export function runsQuery(args: Record<string, unknown>): string {
    const query: string[] = []
    const after = optionalText(args.after)
    if (after) {
        if (!isUuid(after)) throw new RunDetailProblem('The cursor is not one this list returned.')
        query.push(`after=${encodeURIComponent(after)}`)
    }
    const bot = optionalText(args.bot) ?? optionalText(args.botId)
    if (bot) {
        if (!isUuid(bot)) throw new RunDetailProblem('Choose a bot of this space.')
        query.push(`botId=${encodeURIComponent(bot)}`)
    }
    const outcome = optionalText(args.outcome)
    if (outcome) {
        if (!runStatuses.has(outcome)) {
            throw new RunDetailProblem('Outcome is queued, running, waiting, completed, failed, or cancelled.')
        }
        query.push(`outcome=${encodeURIComponent(outcome)}`)
    }
    const started = optionalText(args.started)
    if (started) {
        if (!startedKinds.has(started)) {
            throw new RunDetailProblem('Started is message, schedule, delegation, or initiative.')
        }
        query.push(`started=${encodeURIComponent(started)}`)
    }
    if (args.waiting === true || args.waitingForMe === true) query.push('waitingForMe=true')
    return query.length ? `?${query.join('&')}` : ''
}

export function activityQuery(args: Record<string, unknown>): string {
    const run = optionalText(args.run)
    if (!run) return ''
    if (!isUuid(run)) throw new RunDetailProblem('Choose a run first.')
    return `?runs=${encodeURIComponent(run)}`
}

export function readRunSummary(value: unknown): RunSummaryView {
    const record = objectOf(value, 'The server’s run could not be read.')
    const status = textOf(record, 'status', 'The server’s run could not be read.')
    if (!runStatuses.has(status)) throw new RunDetailProblem('The server’s run could not be read.')
    const summary: RunSummaryView = {
        id: uuidOf(record, 'id', 'The server’s run could not be read.'),
        threadId: uuidOf(record, 'threadId', 'The server’s run could not be read.'),
        botId: uuidOf(record, 'botId', 'The server’s run could not be read.'),
        rootRunId: uuidOf(record, 'rootRunId', 'The server’s run could not be read.'),
        status,
        attempt: intOf(record.attempt, 'The server’s run could not be read.'),
    }
    const reason = optionalField(record.statusReason)
    if (reason) summary.statusReason = reason
    const error = readProblem(record.error)
    if (error) summary.error = error
    const startedAt = optionalField(record.startedAt)
    if (startedAt) summary.startedAt = startedAt
    const finishedAt = optionalField(record.finishedAt)
    if (finishedAt) summary.finishedAt = finishedAt
    return summary
}

export function readRunPage(value: unknown): RunPageView {
    const record = objectOf(value, 'The server’s runs could not be read.')
    if (!Array.isArray(record.runs)) throw new RunDetailProblem('The server’s runs could not be read.')
    const page: RunPageView = { runs: record.runs.map(readRunRow) }
    const next = optionalField(record.next)
    if (next) {
        if (!isUuid(next)) throw new RunDetailProblem('The server’s runs could not be read.')
        page.next = next
    }
    return page
}

export function readWaitingPage(value: unknown): WaitingPageView {
    const record = objectOf(value, 'The server’s waiting calls could not be read.')
    if (!Array.isArray(record.calls)) throw new RunDetailProblem('The server’s waiting calls could not be read.')
    const page: WaitingPageView = { calls: record.calls.map(readWaitingCall) }
    const next = optionalField(record.next)
    if (next) page.next = next
    return page
}

export function readRunUsage(value: unknown): RunUsageView {
    const record = objectOf(value, 'The server’s usage could not be read.')
    const usage: RunUsageView = {
        currency: textOf(record, 'currency', 'The server’s usage could not be read.'),
        own: readUsageFigure(record.own),
    }
    if (record.tree != null) usage.tree = readUsageFigure(record.tree)
    const rate = numberOf(record.modelOutputRate)
    if (rate !== undefined) usage.modelOutputRate = rate
    return usage
}

/** Rebuild past tool calls from ListToolEvents, including work a call handed down. */
export function readActivity(value: unknown, rootRunId?: string): ActivityToolView[] {
    if (!Array.isArray(value)) throw new RunDetailProblem('The server’s tool activity could not be read.')
    const events = value.map(readStoredEvent).filter((event): event is StoredEvent => event !== null)
    const trees = groupTrees(events, rootRunId)
    const tools: ActivityToolView[] = []
    for (const tree of trees) flatten(tree, 0, tools)
    return tools
}

function readRunRow(value: unknown): RunRowView {
    const record = objectOf(value, 'The server’s runs could not be read.')
    const status = textOf(record, 'status', 'The server’s runs could not be read.')
    const started = textOf(record, 'started', 'The server’s runs could not be read.')
    if (!runStatuses.has(status) || !startedKinds.has(started)) {
        throw new RunDetailProblem('The server’s runs could not be read.')
    }
    if (typeof record.waitingForCaller !== 'boolean') throw new RunDetailProblem('The server’s runs could not be read.')
    const row: RunRowView = {
        id: uuidOf(record, 'id', 'The server’s runs could not be read.'),
        threadId: uuidOf(record, 'threadId', 'The server’s runs could not be read.'),
        botId: uuidOf(record, 'botId', 'The server’s runs could not be read.'),
        botName: textOf(record, 'botName', 'The server’s runs could not be read.'),
        status,
        started,
        waitingForCaller: record.waitingForCaller,
    }
    const reason = optionalField(record.statusReason)
    if (reason) row.statusReason = reason
    const error = readProblem(record.error)
    if (error) row.error = error
    const asked = optionalField(record.asked)
    if (asked) row.asked = asked
    const startedAt = optionalField(record.startedAt)
    if (startedAt) row.startedAt = startedAt
    const finishedAt = optionalField(record.finishedAt)
    if (finishedAt) row.finishedAt = finishedAt
    return row
}

function readWaitingCall(value: unknown): WaitingCallView {
    const record = objectOf(value, 'The server’s waiting calls could not be read.')
    const kind = textOf(record, 'kind', 'The server’s waiting calls could not be read.')
    if (!waitingKinds.has(kind)) throw new RunDetailProblem('The server’s waiting calls could not be read.')
    const call: WaitingCallView = {
        id: uuidOf(record, 'id', 'The server’s waiting calls could not be read.'),
        runId: uuidOf(record, 'runId', 'The server’s waiting calls could not be read.'),
        rootRunId: uuidOf(record, 'rootRunId', 'The server’s waiting calls could not be read.'),
        threadId: uuidOf(record, 'threadId', 'The server’s waiting calls could not be read.'),
        botId: uuidOf(record, 'botId', 'The server’s waiting calls could not be read.'),
        botName: textOf(record, 'botName', 'The server’s waiting calls could not be read.'),
        toolName: textOf(record, 'toolName', 'The server’s waiting calls could not be read.'),
        arguments: typeof record.arguments === 'string' ? record.arguments : '',
        kind,
    }
    const title = optionalField(record.toolTitle)
    if (title) call.toolTitle = title
    const since = optionalField(record.since)
    if (since) call.since = since
    return call
}

function readUsageFigure(value: unknown): UsageTotalsView {
    const record = objectOf(value, 'The server’s usage could not be read.')
    const figure: UsageTotalsView = {
        inputTokens: intOf(record.inputTokens, 'The server’s usage could not be read.'),
        outputTokens: intOf(record.outputTokens, 'The server’s usage could not be read.'),
        cachedTokens: record.cachedTokens == null ? 0 : intOf(record.cachedTokens, 'The server’s usage could not be read.'),
        cost: record.cost == null ? null : numberOf(record.cost) ?? null,
    }
    if (record.leavesOutUnpriced === true) figure.leavesOutUnpriced = true
    const currencies = optionalField(record.uncountedCurrencies)
    if (currencies) figure.uncountedCurrencies = currencies
    return figure
}

function readProblem(value: unknown): RunProblem | undefined {
    if (value == null) return undefined
    const record = objectOf(value, 'The server’s run could not be read.')
    return {
        kind: textOf(record, 'kind', 'The server’s run could not be read.'),
        message: textOf(record, 'message', 'The server’s run could not be read.'),
    }
}

function readStoredEvent(value: unknown): StoredEvent | null {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null
    const record = value as Record<string, unknown>
    const seq = sequenceOf(record.seq)
    const runId = typeof record.runId === 'string' ? record.runId : ''
    const type = typeof record.type === 'string' ? record.type : ''
    if (seq === null || !isUuid(runId) || !type) return null
    const data = payloadOf(record.data)
    if (!data) return null
    return { seq, runId, type, data }
}

function groupTrees(events: StoredEvent[], rootRunId?: string): RunNode[] {
    const runToRoot = new Map<string, string>()
    const grouped = new Map<string, StoredEvent[]>()
    const order: string[] = []
    for (const event of events) {
        let rootId = runToRoot.get(event.runId)
        if (!rootId) {
            rootId = event.runId
            runToRoot.set(rootId, rootId)
        }
        if (event.type === 'delegation.started') {
            const child = typeof event.data.childRunId === 'string' ? event.data.childRunId : ''
            if (isUuid(child) && !runToRoot.has(child)) runToRoot.set(child, rootId)
        }
        if (rootRunId && rootId !== rootRunId) continue
        let bucket = grouped.get(rootId)
        if (!bucket) {
            bucket = []
            grouped.set(rootId, bucket)
            order.push(rootId)
        }
        bucket.push(event)
    }
    return order.map((rootId) => {
        const view = startRun(rootId)
        for (const event of grouped.get(rootId) ?? []) applyEvent(view, event)
        settleTree(view)
        return view
    })
}

function startRun(runId: string): RunNode {
    return { runId, status: 'queued', lastSeq: 0, tools: [] }
}

function applyEvent(view: RunNode, event: StoredEvent) {
    if (event.seq <= view.lastSeq) return
    view.lastSeq = event.seq
    if (event.runId === view.runId) applyOwn(view, event)
    else passDown(view, event.runId, (child) => applyOwn(child, event))
}

function applyOwn(view: RunNode, event: StoredEvent) {
    if (
        event.type === 'run.queued' ||
        event.type === 'run.started' ||
        event.type === 'run.waiting' ||
        event.type === 'run.completed' ||
        event.type === 'run.failed' ||
        event.type === 'run.cancelled'
    ) {
        if (typeof event.data.status === 'string') view.status = event.data.status
        if (terminalRun.has(view.status)) settleTools(view)
        return
    }
    if (event.type === 'tool.requested') {
        const toolCallId = typeof event.data.toolCallId === 'string' ? event.data.toolCallId : ''
        if (!isUuid(toolCallId) || view.tools.some((tool) => tool.toolCallId === toolCallId)) return
        view.tools.push({
            toolCallId,
            toolName: typeof event.data.toolName === 'string' ? event.data.toolName : '',
            title: typeof event.data.title === 'string' ? event.data.title : '',
            arguments: typeof event.data.arguments === 'string' ? event.data.arguments : '',
            effect: typeof event.data.effect === 'string' ? event.data.effect : '',
            state: 'requested',
            approvedByPerson: false,
            isError: false,
            preview: '',
            durationMs: 0,
            output: '',
        })
        return
    }
    const toolCallId = typeof event.data.toolCallId === 'string' ? event.data.toolCallId : ''
    const tool = toolCallId ? view.tools.find((item) => item.toolCallId === toolCallId) : undefined
    if (!tool) return
    if (event.type === 'tool.approval_requested') {
        tool.state = 'awaiting_approval'
        tool.approvedByPerson = false
        return
    }
    if (event.type === 'tool.approved') {
        tool.state = 'approved'
        tool.approvedByPerson = true
        return
    }
    if (event.type === 'tool.denied') {
        tool.state = 'denied'
        tool.outcome = 'denied'
        return
    }
    if (event.type === 'tool.started') {
        tool.state = 'running'
        return
    }
    if (event.type === 'tool.output') {
        if (typeof event.data.text === 'string') tool.output += event.data.text
        return
    }
    if (event.type === 'tool.completed') {
        if (typeof event.data.outcome === 'string') {
            tool.state = event.data.outcome
            tool.outcome = event.data.outcome
        }
        tool.isError = event.data.isError === true
        if (typeof event.data.preview === 'string') tool.preview = event.data.preview
        const duration = numberOf(event.data.durationMs)
        if (duration !== undefined) tool.durationMs = duration
        return
    }
    if (event.type === 'delegation.started') {
        const childRunId = typeof event.data.childRunId === 'string' ? event.data.childRunId : ''
        if (!isUuid(childRunId) || tool.child) return
        tool.child = startRun(childRunId)
        tool.target = workTarget(childRunId, event.data.childBotId, event.data.childThreadId)
        return
    }
    if (event.type === 'delegation.completed' && tool.child && typeof event.data.outcome === 'string') {
        tool.outcome = event.data.outcome
    }
}

function passDown(view: RunNode, runId: string, update: (child: RunNode) => void) {
    for (const tool of view.tools) {
        if (!tool.child) continue
        if (holds(tool.child, runId)) {
            if (tool.child.runId === runId) update(tool.child)
            else passDown(tool.child, runId, update)
            return
        }
    }
}

function holds(view: RunNode, runId: string): boolean {
    return view.runId === runId || view.tools.some((tool) => tool.child && holds(tool.child, runId))
}

function settleTree(view: RunNode) {
    if (terminalRun.has(view.status)) settleTools(view)
    for (const tool of view.tools) {
        if (tool.child) settleTree(tool.child)
    }
}

function settleTools(view: RunNode) {
    for (const tool of view.tools) {
        if (openToolStates.has(tool.state)) {
            tool.state = 'cancelled'
            tool.outcome = tool.outcome ?? 'cancelled'
        }
    }
}

function flatten(view: RunNode, depth: number, into: ActivityToolView[]) {
    for (const tool of view.tools) {
        const row: ActivityToolView = {
            toolCallId: tool.toolCallId,
            toolName: tool.toolName,
            title: tool.title,
            state: tool.state,
            approvedByPerson: tool.approvedByPerson,
            isError: tool.isError,
            durationMs: tool.durationMs,
            depth,
        }
        if (tool.target) row.target = tool.target
        if (tool.preview) row.preview = tool.preview
        if (tool.output) row.output = tool.output
        if (tool.arguments) row.arguments = tool.arguments
        if (tool.effect) row.effect = tool.effect
        if (tool.outcome) row.outcome = tool.outcome
        into.push(row)
        if (tool.child) flatten(tool.child, depth + 1, into)
    }
}

function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !isUuid(value)) throw new RunDetailProblem(missing)
    return value
}

function isUuid(value: string): boolean {
    return uuidPattern.test(value) && value !== emptyId
}

function optionalText(value: unknown): string | undefined {
    return typeof value === 'string' && value ? value : undefined
}

function optionalField(value: unknown): string | undefined {
    return typeof value === 'string' && value ? value : undefined
}

function objectOf(value: unknown, problem: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new RunDetailProblem(problem)
    return value as Record<string, unknown>
}

function textOf(record: Record<string, unknown>, name: string, problem: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new RunDetailProblem(problem)
    return value
}

function uuidOf(record: Record<string, unknown>, name: string, problem: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !isUuid(value)) throw new RunDetailProblem(problem)
    return value
}

function intOf(value: unknown, problem: string): number {
    const parsed = numberOf(value)
    if (parsed === undefined || !Number.isInteger(parsed)) throw new RunDetailProblem(problem)
    return parsed
}

function numberOf(value: unknown): number | undefined {
    if (typeof value === 'number' && Number.isFinite(value)) return value
    if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return Number(value)
    return undefined
}

function sequenceOf(value: unknown): number | null {
    const parsed = numberOf(value)
    if (parsed === undefined || !Number.isInteger(parsed) || parsed < 0) return null
    return parsed
}

function payloadOf(value: unknown): Record<string, unknown> | null {
    if (value && typeof value === 'object' && !Array.isArray(value)) return value as Record<string, unknown>
    if (typeof value !== 'string' || !value) return {}
    try {
        const parsed = JSON.parse(value) as unknown
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
        return parsed as Record<string, unknown>
    } catch {
        return null
    }
}
