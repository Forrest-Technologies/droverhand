import type { Activity, Message } from './client.ts'
import type { Handoff, Work } from './richHistory.ts'

export type OpenWork = {
    target: Work
    outcome: string
    source?: Handoff['source']
}

export function workLabel(outcome: string) {
    switch (outcome) {
        case 'done': return 'Replied'
        case 'failed': return 'Failed'
        case 'stopped': return 'Stopped'
        case 'waiting': return 'Waiting'
        case 'running': return 'Working'
        default: return 'Outcome unknown'
    }
}

// Child threads have no root run. Only the originating handoff can say when to stop following.
export function workOutcome(work: OpenWork, run: string | undefined, activity: Activity | undefined, messages: Message[]) {
    const { target, source, outcome } = work
    if ((outcome !== 'running' && outcome !== 'waiting') || !source) return outcome
    const live = activity?.tools.find(tool => tool.toolCallId === source.call)?.handoff
    if (live?.target?.run === target.run && live.target.bot === target.bot && live.target.thread === target.thread &&
        live.outcome !== 'running') return live.outcome
    for (const message of messages) {
        if (message.withheld) continue
        if (message.role === 'exchange') {
            const request = message.handoffs?.find(item => item.source?.call === source.call &&
                item.source.run === source.run && item.target?.run === target.run &&
                item.target.bot === target.bot && item.target.thread === target.thread)
            if (request) return request.outcome
        }
        if (message.runId !== source.run) continue
        const stored = message.handoffs?.find(item => item.source?.call === source.call &&
            item.source.run === source.run && (!item.bot || item.bot === target.bot))
        if (stored && stored.outcome !== 'running') return stored.outcome
    }
    return run === source.run || outcome === 'waiting' ? outcome : 'unknown'
}
