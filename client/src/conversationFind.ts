// Find in one open conversation: the words, their matches, the current one, and what is said about them.
// It holds no controls and draws nothing. What a person looks for stays in memory: never logged, never stored.
import type { Message } from './client.ts'
import { findable, sameWords, type Segment } from './findText.ts'
import { findBudget, findIn, needleOf, type FindOptions, type Needle, type Range } from './textFinder.ts'

/** What a search result asks of the conversation it opens. It travels in client state, never in an address. */
export type FindRequest = { text: string; message: string }

export type FindMatch = { message: string; part: string; start: number; length: number }
export type FindView = FindOptions & {
    open: boolean
    query: string
    matches: FindMatch[]
    /** The place of the current match, or -1. */
    index: number
    counting: boolean
    /** Matches counted so far. `matches` waits for the whole count, so a long one doesn't redraw every frame. */
    found: number
    status: string
    /** The words for a screen reader. A new turn is said again, even with the same words. */
    spoken?: { words: string; turn: number }
    /** Goes up when the conversation should show the current match. */
    landing: number
}
export type Marks = { parts: ReadonlyMap<string, Range[]>; current?: { part: string; start: number; landing: number } }

export type FindHost = {
    changed: (view: FindView) => void
    /** Runs later and returns how to cancel it. */
    later: (run: () => void, delay: number) => () => void
    now: () => number
    /** Who wrote a bot's reply. */
    bot: () => string
    budget?: number
}

/** The wait after a key press, in milliseconds. */
export const findDelay = 150
// Leaves half of a 60 Hz frame to drawing and input.
const frameTime = 8
// Reading a reply's Markdown takes about this many times as long as searching the same text.
const readingCost = 8
const contextWords = 12

type Match = FindMatch & { segment: number }
type Place = { message: string; part?: string; segment: number; start: number }
type Entry = {
    row: Message
    segments?: Segment[]
    matches: Match[]
    segment: number
    from: number
    /** What this message was last read for. */
    needle?: Needle
}
type Marked = { matches: Match[]; count: number; current?: Match; landing: number; marks: Marks }

const closed: FindView = {
    open: false, query: '', matchCase: false, wholeWord: false,
    matches: [], index: -1, counting: false, found: 0, status: '', landing: 0,
}
const nothing = { matches: [], index: -1, counting: false, found: 0, status: '', spoken: undefined }

export type ConversationFind = ReturnType<typeof createConversationFind>

export function createConversationFind(host: FindHost) {
    const budget = host.budget ?? findBudget
    let view = closed
    let rows: Message[] = []
    let partial = false
    let entries = new Map<string, Entry>()
    let order = new Map<string, number>()
    let marked = new Map<string, Marked>()
    let needle: Needle | undefined
    let queue: Entry[] = []
    let place: Place | undefined
    let opened: string | undefined
    let announce = false
    let examined = 0
    let turn = 0
    let waiting = false
    let cancel: (() => void) | undefined

    function publish(change: Partial<FindView>) {
        view = { ...view, ...change }
        host.changed(view)
    }

    const say = (words: string) => ({ spoken: { words, turn: ++turn } })

    function stop() {
        cancel?.()
        cancel = undefined
        waiting = false
    }

    function forget() {
        stop()
        needle = place = opened = undefined
        queue = []
        marked = new Map()
        announce = false
    }

    function read(next: Message[]) {
        const known = entries
        entries = new Map(next.map(row => {
            const entry = known.get(row.id)
            if (!entry || !sameWords(entry.row, row)) return [row.id, { row, matches: [], segment: 0, from: 0 }]
            entry.row = row
            return [row.id, entry]
        }))
        if (place && !entries.has(place.message)) {
            const following = [...order.keys()].slice(order.get(place.message)! + 1)
            const message = following.find(id => entries.has(id)) ?? next[0]?.id
            place = message ? { message, segment: 0, start: 0 } : undefined
        }
        order = new Map(next.map((row, index) => [row.id, index]))
    }

    /** Reads one bounded slice. True while more remains. */
    function step() {
        let room = budget
        while (needle && queue.length && room > 0) {
            const [entry] = queue
            if (!entry.segments) {
                entry.segments = findable(entry.row)
                room -= entry.row.text.length * readingCost
                continue
            }
            const segment = entry.segments[entry.segment]
            if (!segment) {
                entry.needle = needle
                queue.shift()
                continue
            }
            const found = findIn(segment.text, needle, entry.from, Math.min(room, segment.text.length - entry.from))
            for (const start of found.starts) entry.matches.push({
                message: entry.row.id, part: segment.part, segment: entry.segment, start, length: needle.words.length,
            })
            examined += found.examined
            room -= found.examined
            entry.from = found.next
            if (entry.from < segment.text.length) continue
            entry.segment++
            entry.from = 0
        }
        return queue.length > 0
    }

    function run() {
        const until = host.now() + frameTime
        while (step() && host.now() < until);
        if (!queue.length) return settle()
        cancel = host.later(run, 0)
        let found = 0
        for (const entry of entries.values()) found += entry.matches.length
        publish({
            ...announce && !place && view.matches.length && nothing,
            counting: true, found, status: 'Counting, ' + found + ' so far',
        })
    }

    // A message keeps what it was read for, so only a new or changed one is read again.
    function start() {
        queue = [...entries.values()].filter(entry => entry.needle !== needle)
        run()
    }

    function collect() {
        const matches: Match[] = []
        for (const entry of entries.values()) for (const match of entry.matches) matches.push(match)
        return matches
    }

    const compare = (a: Place, b: Place) =>
        order.get(a.message)! - order.get(b.message)! || a.segment - b.segment || a.start - b.start

    const from = (matches: Match[], at: Place) => matches.findIndex(match => compare(match, at) >= 0)

    /** The current match, or the next one after the place it had. */
    function locate(matches: Match[]) {
        if (!place || !matches.length) return -1
        const at = place
        const kept = matches.findIndex(match => isAt(match, at))
        return kept >= 0 ? kept : Math.max(0, from(matches, at))
    }

    function settle() {
        cancel = undefined
        const matches = collect()
        const fresh = announce
        const held = place
        announce = false
        if (fresh && !place) place = opened ? matches.find(match => match.message === opened) : matches[0]
        const index = locate(matches)
        const current = matches[index]
        const lost = held && !(current && isAt(current, held))
        place = current
        const status = statusOf(matches.length, index)
        if (!fresh && !lost && !view.counting && status === view.status && sameList(matches, view.matches)) return
        publish({
            matches, index, status, counting: false, found: matches.length,
            ...fresh && say(totalOf(matches.length)),
            ...fresh && current && { landing: view.landing + 1 },
            ...lost && say(current ? said(current, index, matches.length) : totalOf(0)),
        })
    }

    const where = () => partial ? ' in loaded messages' : ''
    const totalOf = (count: number) =>
        (count ? counted(count) : 'No matches for ' + view.query.trim()) + where()
    const statusOf = (count: number, index: number) =>
        (!count ? 'No matches' : index < 0 ? counted(count) : index + 1 + ' of ' + count) + where()

    function search() {
        stop()
        needle = needleOf(view.query, view)
        place = undefined
        marked = new Map()
        for (const entry of entries.values()) {
            entry.matches = []
            entry.segment = entry.from = 0
            entry.needle = undefined
        }
        announce = !!needle
        if (needle) start()
        else publish(nothing)
    }

    function said(match: Match, index: number, count: number) {
        const { row, segments } = entries.get(match.message)!
        const speaker = row.role === 'assistant' ? host.bot() + '’s reply'
            : row.role !== 'user' ? 'the conversation' : row.owned ? 'your message' : 'a member’s message'
        return 'Match ' + (index + 1) + ' of ' + count + ', in ' + speaker + ', ' +
            around(segments![match.segment].text, match.start, match.length)
    }

    function move(by: 1 | -1) {
        if (!view.open) return
        if (waiting) return search()
        const matches = collect()
        if (!matches.length) return
        const index = locate(matches)
        const next = index >= 0 ? index + by : beside(matches, by)
        const to = (next + matches.length) % matches.length
        const wrapped = next === matches.length ? 'Back at the first match. ' : next < 0 ? 'At the last match. ' : ''
        place = matches[to]
        publish({
            matches, index: to, landing: view.landing + 1,
            status: view.counting ? view.status : statusOf(matches.length, to),
            ...say(wrapped + said(matches[to], to, matches.length)),
        })
    }

    // A search result can name a message that has none of the words as typed. Stepping goes on from there.
    function beside(matches: Match[], by: 1 | -1) {
        const after = opened ? from(matches, { message: opened, segment: 0, start: 0 }) : 0
        if (by > 0) return Math.max(0, after)
        return after > 0 ? after - 1 : matches.length - 1
    }

    return {
        get view() { return view },
        /** Characters matched so far, for the tests and the bench. */
        get examined() { return examined },
        /** Opens on the last words, or on a search result's words at its message. */
        show(request?: FindRequest) {
            if (view.open && !request) return
            if (!view.open) read(rows)
            opened = request?.message
            publish({ open: true, query: request?.text ?? view.query })
            if (view.query.trim()) search()
        },
        close() {
            forget()
            publish({ ...nothing, open: false })
        },
        /** Forgets the words and everything read, when the conversation closes. */
        reset() {
            forget()
            entries = new Map()
            publish(closed)
        },
        type(query: string) {
            stop()
            opened = undefined
            publish({ query })
            if (!query.trim()) return search()
            waiting = true
            cancel = host.later(search, findDelay)
        },
        toggle(option: keyof FindOptions) {
            publish({ [option]: !view[option] })
            if (view.open && view.query.trim()) search()
        },
        next: () => move(1),
        previous: () => move(-1),
        /** The next messages were asked for: says the new count and shows the current match again. */
        more() {
            announce = !!needle
        },
        /** Takes the messages on screen. `incomplete` while the server holds others. */
        update(next: Message[], incomplete: boolean) {
            if (next === rows && incomplete === partial) return
            rows = next
            partial = incomplete
            if (!view.open) return
            read(next)
            if (!needle || waiting) return
            cancel?.()
            start()
        },
        /** One message's matches: the same object for as long as they stay the same. */
        marksFor(message: string): Marks | undefined {
            const matches = entries.get(message)?.matches
            if (!view.open || !matches?.length) return
            const now = view.matches[view.index] as Match | undefined
            const current = now?.message === message ? now : undefined
            const landing = current ? view.landing : 0
            const known = marked.get(message)
            if (known?.matches === matches && known.count === matches.length &&
                known.current === current && known.landing === landing) return known.marks
            const marks = marksOf(matches, current, landing)
            marked.set(message, { matches, count: matches.length, current, landing, marks })
            return marks
        },
    }
}

const isAt = (match: Match, place: Place) =>
    match.message === place.message && match.part === place.part && match.start === place.start

const sameList = (a: FindMatch[], b: FindMatch[]) => a.length === b.length && a.every((match, at) => match === b[at])

function marksOf(matches: Match[], current: Match | undefined, landing: number): Marks {
    const parts = new Map<string, Range[]>()
    for (const match of matches) {
        const ranges = parts.get(match.part) ?? []
        ranges.push({ start: match.start, length: match.length, current: match === current })
        parts.set(match.part, ranges)
    }
    return { parts, current: current && { part: current.part, start: current.start, landing } }
}

const counted = (count: number) => count + (count === 1 ? ' match' : ' matches')

/** The match with the words beside it, twelve in all at most. */
function around(text: string, start: number, length: number) {
    let from = start
    let to = start + length
    while (from > 0 && !/\s/.test(text[from - 1])) from--
    while (to < text.length && !/\s/.test(text[to])) to++
    const words = (part: string) => part.split(/\s+/).filter(Boolean)
    const middle = words(text.slice(from, to))
    // Long lines are cut, not read whole.
    const before = words(text.slice(Math.max(0, from - 400), from))
    const following = words(text.slice(to, to + 400))
    const room = Math.max(0, contextWords - middle.length)
    const ahead = Math.min(before.length, Math.max(Math.floor(room / 2), room - following.length))
    return [...before.slice(before.length - ahead), ...middle, ...following.slice(0, room - ahead)]
        .slice(0, contextWords).join(' ')
}
