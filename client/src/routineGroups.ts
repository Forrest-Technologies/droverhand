import type { BotRoutine } from './botRoutines.ts'

export function routineGroups(rows: BotRoutine[], zone: string) {
    const day = new Intl.DateTimeFormat(undefined, {
        timeZone: zone,
        weekday: 'long',
        month: 'long',
        day: 'numeric',
        year: 'numeric',
    })
    const time = (row: BotRoutine) => (row.nextRunAt ? Date.parse(row.nextRunAt) : NaN)
    const groups = new Map<string, BotRoutine[]>()
    const off: BotRoutine[] = []
    const calls: BotRoutine[] = []
    const pending: BotRoutine[] = []
    const timed: BotRoutine[] = []
    for (const row of rows) {
        if (!row.enabled) off.push(row)
        else if (row.trigger === 'call') calls.push(row)
        else if (!Number.isFinite(time(row))) pending.push(row)
        else timed.push(row)
    }
    for (const row of timed.sort((a, b) => time(a) - time(b))) {
        const key = day.format(time(row))
        if (!groups.has(key)) groups.set(key, [])
        groups.get(key)?.push(row)
    }
    if (pending.length) groups.set('No next time scheduled', pending)
    if (calls.length) groups.set('Incoming calls', calls)
    return { groups, off }
}
