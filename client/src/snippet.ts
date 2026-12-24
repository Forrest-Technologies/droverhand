// A search result shows the plain words of a message, so its Markdown marks go and the found places move with them.
import type { Mark } from './search.ts'

const tokens = /`[^`\n]*`|`|\*\*|__|~~|\[(?=[^[\]\n]*\]\([^)\s]*\))|\]\([^)\s]*\)|^#{1,6} /gm

export type Snippet = { text: string; matches: Mark[] }

export function stripMarkdown(snippet: string, matches: Mark[]): Snippet {
    const gone = new Uint8Array(snippet.length)
    for (const { 0: token, index } of snippet.matchAll(tokens)) {
        // Marks inside code are part of the code.
        const code = token.length > 1 && token.startsWith('`')
        if (code) gone[index] = gone[index + token.length - 1] = 1
        else gone.fill(1, index, index + token.length)
    }
    const moved: number[] = []
    let text = ''
    for (let at = 0; at < snippet.length; at++) {
        moved.push(text.length)
        if (!gone[at]) text += /\s/.test(snippet[at]) ? ' ' : snippet[at]
    }
    moved.push(text.length)
    return {
        text,
        matches: matches
            .map(({ start, length }) => ({ start: moved[start], length: moved[start + length] - moved[start] }))
            .filter(({ length }) => length > 0),
    }
}

const plain = (text: string) => text.replace(/\s+/g, ' ').trim().toLowerCase()

/** What find looks for in the opened conversation. It needs one run of text, and a result can match words that stand apart. */
export function wordsToFind(query: string, { text, matches }: Snippet) {
    if (!matches.length || plain(text).includes(plain(query))) return query.trim()
    const runs: Mark[] = []
    for (const { start, length } of [...matches].sort((left, right) => left.start - right.start)) {
        const last = runs.at(-1)
        if (last && !text.slice(last.start + last.length, start).trim()) last.length = Math.max(last.length, start + length - last.start)
        else runs.push({ start, length })
    }
    const { start, length } = runs.reduce((best, run) => run.length > best.length ? run : best)
    return text.slice(start, start + length)
}
