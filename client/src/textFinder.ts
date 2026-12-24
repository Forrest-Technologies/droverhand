// Finds words in one piece of text, a bounded stretch at a time. Every offset is an offset in the
// original text: folding never changes a length.

/** Characters looked at in one step. */
export const findBudget = 20_000

export type FindOptions = { matchCase: boolean; wholeWord: boolean }
export type Needle = FindOptions & { words: string }
export type Range = { start: number; length: number; current: boolean }

const wordCharacter = /^[\p{L}\p{M}\p{N}_]$/u

export function needleOf(query: string, options: FindOptions): Needle | undefined {
    const words = fold(query.trim().replace(/\s+/g, ' '), options.matchCase)
    return words ? { ...options, words } : undefined
}

export function fold(text: string, matchCase: boolean) {
    const spaced = text.replace(/\s/g, ' ')
    if (matchCase) return spaced
    const low = spaced.toLowerCase()
    // A few letters grow when they are lowered. Those keep their own form, so offsets hold.
    const kept = low.length === text.length ? low : [...spaced].map(letter => {
        const small = letter.toLowerCase()
        return small.length === letter.length ? small : letter
    }).join('')
    return kept.replaceAll('ς', 'σ')
}

/** Looks for matches that start in the next `room` characters. `next` is where to go on from. */
export function findIn(text: string, needle: Needle, from: number, room: number) {
    const { words, matchCase, wholeWord } = needle
    const end = Math.min(text.length, from + room + words.length - 1)
    const stretch = fold(text.slice(from, end), matchCase)
    const starts: number[] = []
    let at = stretch.indexOf(words)
    let next = from + room
    while (at >= 0) {
        const start = from + at
        const matched = !wholeWord || isWhole(text, start, start + words.length)
        if (matched) {
            starts.push(start)
            next = Math.max(next, start + words.length)
        }
        at = stretch.indexOf(words, at + (matched ? words.length : 1))
    }
    return { starts, next, examined: end - from }
}

function isWhole(text: string, start: number, end: number) {
    return !joined(text, start) && !joined(text, end)
}

// Two word characters side by side belong to one word.
function joined(text: string, at: number) {
    const before = [...text.slice(Math.max(0, at - 2), at)].at(-1)
    const after = [...text.slice(at, at + 2)][0]
    return !!before && !!after && wordCharacter.test(before) && wordCharacter.test(after)
}

/** Cuts drawn text where its matches begin and end. `offset` is where the text stands in its part. */
export function cut(text: string, offset: number, ranges: Range[]) {
    const pieces: { text: string; match?: 'one' | 'current' }[] = []
    let at = 0
    for (const { start, length, current } of ranges) {
        const from = Math.max(at, start - offset)
        const to = Math.min(text.length, start + length - offset)
        if (to <= from) continue
        if (from > at) pieces.push({ text: text.slice(at, from) })
        pieces.push({ text: text.slice(from, to), match: current ? 'current' : 'one' })
        at = to
    }
    if (at < text.length) pieces.push({ text: text.slice(at) })
    return pieces
}
