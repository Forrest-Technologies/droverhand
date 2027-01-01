export type Totals = {
    cost?: number | null
    inputTokens: number
    outputTokens: number
    cachedTokens: number
    leavesOutUnpriced?: boolean
    uncountedCurrencies?: string
}
export type Filter = 'All' | 'Waiting for me' | 'Failed'
export function runFilter(filter: Filter) {
    if (filter === 'All') return {}
    return filter === 'Failed' ? { outcome: 'failed' } : { waiting: true }
}
export function price(data: Totals, currency: string) {
    if (data.cost == null) return 'Cost unavailable'
    const amount = data.cost.toLocaleString('en-US', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 8,
    })
    const partial = data.leavesOutUnpriced || data.uncountedCurrencies
    return (
        (partial ? 'Partial cost: ' : 'Cost: ') +
        (data.cost > 0 && data.cost < 0.00000001 ? '<0.00000001' : amount) +
        ' ' +
        currency
    )
}
export function statusName(status: string) {
    const plain = status.replaceAll('_', ' ')
    return plain.slice(0, 1).toUpperCase() + plain.slice(1)
}

export type RunToolState = {
    state: string
    outcome?: string
    isError?: boolean
}

const openToolStates = new Set(['requested', 'awaiting_approval', 'approved', 'running'])

export function runActive(status: string): boolean {
    return status === 'queued' || status === 'running' || status === 'waiting'
}

export function runStatusName(status: string, statusReason?: string): string {
    if (status === 'cancelled') return 'Stopped'
    if (status === 'completed') return 'Completed'
    if (status === 'failed') return 'Failed'
    if (status === 'queued') return 'Queued'
    if (status === 'running') return 'Running'
    if (status === 'waiting') {
        if (statusReason === 'awaiting_takeover') return 'Waiting for you to take over the screen'
        if (statusReason === 'awaiting_input') return 'Waiting for private input'
        if (statusReason === 'awaiting_approval') return 'Waiting for an approval'
        return 'Waiting'
    }
    return statusName(status)
}

const reasonWords: Record<string, string> = {
    awaiting_input: 'Open the chat to review the private request.',
    awaiting_approval: 'A tool call is waiting for a person to approve it.',
    awaiting_takeover: 'A person is needed at the sandbox screen.',
    cancelled_by_user: 'Stopped by a person.',
    cancelled_by_parent: 'Stopped because the run above it stopped.',
}

export function runReasonText(statusReason?: string): string | undefined {
    return statusReason ? reasonWords[statusReason] : undefined
}

export function toolStateName(tool: RunToolState): string {
    if (tool.state === 'requested') return 'Requested'
    if (tool.state === 'awaiting_approval') return 'Waiting for you'
    if (tool.state === 'approved') return 'Approved'
    if (tool.state === 'running') return 'Running'
    if (tool.state === 'completed') return tool.isError ? 'Failed' : 'Done'
    if (tool.state === 'failed') return 'Failed'
    if (tool.state === 'denied') return 'Denied'
    if (tool.state === 'interrupted') return 'Interrupted, outcome unknown'
    if (tool.state === 'cancelled') return 'Stopped'
    if (tool.isError) return 'Failed'
    return statusName(tool.state || tool.outcome || 'unknown')
}

export function toolIsOpen(tool: RunToolState): boolean {
    return openToolStates.has(tool.state)
}

export type RunToolProgress = RunToolState & {
    toolName: string
    title: string
    preview?: string
    output?: string
    arguments?: string
    effect?: string
    durationMs: number
    approvedByPerson: boolean
    depth: number
}

/** The newest non-empty line of machine output, with long lines trimmed from the front. */
export function latestLine(text?: string, limit = 180): string {
    if (!text) return ''
    const lines = text
        .replace(/\r\n?/g, '\n')
        .split('\n')
        .map((line) => line.trimEnd())
        .filter((line) => line.trim())
    const last = lines.at(-1) ?? ''
    return last.length > limit ? '…' + last.slice(-(limit - 1)) : last
}

/** One line for a collapsed tool card: progress first, then result, then arguments. */
export function toolDetail(tool: RunToolProgress): string {
    const output = latestLine(tool.output)
    if (output) return output
    const preview = latestLine(tool.preview)
    if (preview) return preview
    if (tool.arguments) {
        const args = latestLine(tool.arguments, 220)
        if (args) return args
    }
    if (tool.effect && tool.effect !== 'allow' && tool.effect !== 'ask') return tool.effect
    return ''
}

export function toolOutputLabel(tool: RunToolState): string {
    if (toolIsOpen(tool)) return 'Output so far'
    if (tool.state === 'interrupted' || tool.state === 'cancelled') return 'Partial output'
    if (tool.outcome === 'interrupted' || tool.outcome === 'cancelled') return 'Partial output'
    return 'Output'
}

export function toolOutcomeText(tool: RunToolState): string | undefined {
    if (tool.state === 'interrupted' || tool.outcome === 'interrupted') {
        return 'Interrupted. Whether the action took effect is unknown.'
    }
    if (tool.state === 'cancelled' || tool.outcome === 'cancelled') {
        return 'Stopped before the call finished. Output already received is kept.'
    }
    if (tool.state === 'denied' || tool.outcome === 'denied') return 'Denied by a person.'
    if (tool.state === 'failed' || tool.isError) return 'Failed.'
    return undefined
}
