export const frequencies: Record<string, string> = {
    daily: 'Every day',
    weekdays: 'Weekdays',
    days: 'Chosen days',
    monthly: 'Day of the month',
    hours: 'Every few hours',
    custom: 'Custom schedule',
}

export const replies: Record<string, string> = {
    same_thread: 'Same conversation',
    only_when_needed: 'Only when needed',
    daily_review: 'Daily review',
}

export const quietReply: Record<string, string> = {
    only_when_needed: 'Posts in your main chat with this bot when there is something to report. A failure opens its own chat.',
    daily_review: 'Reviews recent private chats and posts suggestions in your main chat with this bot. A failure opens its own chat.',
}

export const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

export function deviceZone() {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
    } catch {
        return 'UTC'
    }
}

export function readSchedule(cron = '0 9 * * *') {
    const result = {
        frequency: 'custom',
        time: '09:00',
        interval: '2',
        monthDay: '1',
        days: [] as string[],
        custom: cron,
    }
    const [minute, hour, date, month, weekdays, ...extra] = cron.trim().split(/\s+/)
    if (month !== '*' || !weekdays || extra.length || !/^([0-5]?\d)$/.test(minute)) return result
    if (minute === '0' && /^\*\/([1-9]|1\d|2[0-3])$/.test(hour) && date === '*' && weekdays === '*')
        return { ...result, frequency: 'hours', interval: hour.slice(2) }
    if (!/^([01]?\d|2[0-3])$/.test(hour)) return result
    result.time = hour.padStart(2, '0') + ':' + minute.padStart(2, '0')
    if (date === '*') {
        if (weekdays === '*') result.frequency = 'daily'
        else if (weekdays === '1-5') result.frequency = 'weekdays'
        else if (/^[0-6](,[0-6])*$/.test(weekdays)) {
            result.frequency = 'days'
            result.days = weekdays.split(',')
        }
    } else if (weekdays === '*' && /^([1-9]|[12]\d|3[01])$/.test(date)) {
        result.frequency = 'monthly'
        result.monthDay = date
    }
    return result
}

export function cronFor(schedule: ReturnType<typeof readSchedule>) {
    const { frequency, time, interval, monthDay, days, custom } = schedule
    if (frequency === 'custom') return custom.trim()
    if (frequency === 'hours')
        return /^([1-9]|1\d|2[0-3])$/.test(interval) ? '0 */' + interval + ' * * *' : ''
    if (!/^([01]?\d|2[0-3]):[0-5]\d$/.test(time)) return ''
    const [hour, minute] = time.split(':').map(Number)
    const date = frequency === 'monthly' ? monthDay : '*'
    if (frequency === 'monthly' && !/^([1-9]|[12]\d|3[01])$/.test(date)) return ''
    const weekday = frequency === 'days' ? days.join(',') : frequency === 'weekdays' ? '1-5' : '*'
    return weekday ? [minute, hour, date, '*', weekday].join(' ') : ''
}

export function scheduleWords(cron: string, zone: string) {
    const { frequency, time, interval, monthDay, days: chosen } = readSchedule(cron)
    if (frequency === 'custom') return cron + ' in ' + zone
    if (frequency === 'hours')
        return (interval === '1' ? 'Hourly' : 'Every ' + interval + ' hours from midnight') + ' in ' + zone
    const when =
        frequency === 'days'
            ? chosen.map((index) => days[Number(index)]).join(', ')
            : frequency === 'monthly'
              ? 'Day ' + monthDay + ' of each month'
              : frequencies[frequency]
    return when + ' at ' + time + ' in ' + zone
}

export function localTime(instant: string, zone: string) {
    try {
        return new Intl.DateTimeFormat(undefined, {
            timeZone: zone,
            month: 'short',
            day: 'numeric',
            hour: 'numeric',
            minute: '2-digit',
            timeZoneName: 'short',
        }).format(new Date(instant))
    } catch {
        return instant
    }
}
