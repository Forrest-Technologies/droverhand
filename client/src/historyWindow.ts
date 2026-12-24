// What a conversation reads again when it already holds more than a page. A link to an old message,
// or a search through earlier ones, can leave thousands of messages held. A refresh still reads one page.
import type { Message } from './client.ts'

export type HistoryCursor = { before?: string; from?: string }

const placed = (held: Message[]) => held.filter(row => !row.pending)

/**
 * The last page of what is held, to the newest message. With `below`, a row above that page, it is
 * the page that ends just above `below`.
 */
export function refreshCursor(held: Message[], pageSize: number, below?: string): HistoryCursor {
    const rows = placed(held)
    let start = Math.max(0, rows.length - pageSize)
    // A tool's result can arrive later in the same run, so a run is always read whole.
    while (start && rows[start].runId && rows[start].runId === rows[start - 1].runId) start--
    const end = rows.findIndex(row => row.id === below)
    return end >= 0 && end <= start ? { before: below } : { from: rows[start]?.id }
}

export function rowAfter(held: Message[], id: string | undefined) {
    const rows = placed(held)
    const at = rows.findIndex(row => row.id === id)
    return at < 0 ? undefined : rows[at + 1]?.id
}

/** Puts a page into the rows held. A page that ends at the newest message and shares no row replaces them. */
export function joinPage(held: Message[], page: Message[], before?: string) {
    const from = held.findIndex(row => row.id === page[0]?.id)
    const to = before ? held.findIndex(row => row.id === before) : -1
    if (to < 0) return from < 0 ? page : [...held.slice(0, from), ...page]
    return [...held.slice(0, Math.max(0, from)), ...page, ...held.slice(to)]
}
