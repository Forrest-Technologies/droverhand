// What narrows a search over every conversation, and the chips that say so.
import type { SearchArgs, SearchSender } from './search.ts'

export type Named = { id: string; name: string }
export type SearchDate = 'any' | 'week' | 'month' | 'year' | 'custom'
export type SearchFilters = {
    bots: Named[]
    project?: Named
    date: SearchDate
    /** The days of a custom range, as they were typed. */
    since: string
    until: string
    from?: SearchSender
    mine: boolean
}
export type FilterChip = { key: string; label: string; without: SearchFilters }

export const noFilters: SearchFilters = { bots: [], date: 'any', since: '', until: '', mine: false }
export const dateChoices: { id: SearchDate; name: string }[] = [
    { id: 'any', name: 'Any time' }, { id: 'week', name: 'Past week' }, { id: 'month', name: 'Past month' },
    { id: 'year', name: 'Past year' }, { id: 'custom', name: 'Custom range' },
]
export const senderChoices: { value?: SearchSender; title: string }[] = [
    { title: 'Anyone' }, { value: 'Person', title: 'Me' }, { value: 'Bot', title: 'The bot' },
]
const days = { week: 7, month: 30, year: 365 }

/** The start of a day here, or of a day after it. */
function dayStart(text: string, after = 0) {
    const [, year, month, day] = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text.trim())?.map(Number) ?? []
    if (!year) return
    const start = new Date(year, month - 1, day)
    if (start.getMonth() !== month - 1 || start.getDate() !== day) return
    return new Date(year, month - 1, day + after)
}

export function dayProblem(text: string) {
    return text.trim() && !dayStart(text) ? 'Write the date as YYYY-MM-DD.' : undefined
}

/** What the filters ask of the server. A day that cannot be read yet asks nothing. */
export function filterArgs({ bots, project, date, since, until, from, mine }: SearchFilters, now: number): Omit<SearchArgs, 'query'> {
    const args: Omit<SearchArgs, 'query'> = {}
    if (bots.length) args.bots = bots.map(bot => bot.id)
    if (project) args.project = project.id
    if (from) args.from = from
    if (mine) args.mine = true
    if (date === 'custom') {
        const first = dayStart(since)
        const end = dayStart(until, 1)
        if (first) args.since = first.toISOString()
        // The day itself counts, up to its last moment.
        if (end) args.until = new Date(end.getTime() - 1).toISOString()
    } else if (date !== 'any') args.since = new Date(now - days[date] * 24 * 60 * 60 * 1000).toISOString()
    return args
}

export function filterChips(filters: SearchFilters): FilterChip[] {
    const { bots, project, date, since, until, from, mine } = filters
    const chips: FilterChip[] = bots.map(bot => ({
        key: 'bot:' + bot.id, label: bot.name, without: { ...filters, bots: bots.filter(other => other.id !== bot.id) },
    }))
    const add = (key: string, label: string, change: Partial<SearchFilters>) =>
        chips.push({ key, label, without: { ...filters, ...change } })
    if (project) add('project', project.name, { project: undefined })
    if (date === 'custom') {
        // The range stays while the other day still bounds it.
        if (dayStart(since)) add('since', 'Since ' + since.trim(), { since: '', date: dayStart(until) ? date : 'any' })
        if (dayStart(until)) add('until', 'Until ' + until.trim(), { until: '', date: dayStart(since) ? date : 'any' })
    } else if (date !== 'any') add('date', dateChoices.find(choice => choice.id === date)!.name, { date: 'any' })
    if (from) add('from', from === 'Person' ? 'From me' : 'From the bot', { from: undefined })
    if (mine) add('mine', 'Mine only', { mine: false })
    return chips
}
