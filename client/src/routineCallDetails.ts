import type { BotRoutine } from './botRoutines.ts'

export function callUsage(routine: BotRoutine, now = new Date()) {
    // The server keeps the previous day's counters until another call arrives.
    const stale = routine.callsDay && routine.callsDay !== now.toISOString().slice(0, 10)
    const used = stale ? 0 : routine.callsStartedToday
    const cap = routine.callsADayCap
    if (used == null) return null
    return {
        label:
            cap == null ? `${used} ${used === 1 ? 'call' : 'calls'} today` : `${used} of ${cap} calls today`,
        reached: cap != null && used >= cap,
    }
}

export function callLimit(text: string) {
    if (text === '') return null
    const value = Number(text)
    return /^\d+$/.test(text) && value > 0 && value <= 2_147_483_647 ? value : undefined
}

const outcomes = new Map([
    ['started', 'Started'],
    ['filtered', 'Filtered'],
    ['rate_limited', 'Rate limited'],
    ['capped', 'Over the daily limit'],
    ['repeated', 'Repeated'],
    ['refused', 'Refused'],
])

export function deliveryOutcome(outcome: string, runId: string | null) {
    if (outcome === 'started' && !runId) return 'Queued'
    return outcomes.get(outcome) ?? 'Unknown outcome'
}
