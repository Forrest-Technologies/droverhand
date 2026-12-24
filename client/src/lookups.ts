// What a bot looked up or filed while it answered: a search of past conversations, and the knowledge
// tools. The names, titles and texts are untrusted, so they are shown as text, and a link is followed
// only when it names a page or a message by its id.

import { decode, record, validId } from './agentCards.ts'
import type { Message } from './client.ts'

export type PagePlace = { base: string; page: string }
export type LookedUpPage = PagePlace & { title: string }
export type Passage = {
    text: string
    at: string
    /** Left out for one of the bot's own notes. */
    message?: { thread: string; id: string }
}
export type Lookup = { toolCallId: string } & (
    | { kind: 'passages'; query: string; passages: Passage[]; problem?: string }
    | { kind: 'pages'; query: string; pages: LookedUpPage[] }
    | { kind: 'page'; verb: 'Read' | 'Created' | 'Changed' | 'Linked'; page: LookedUpPage; change?: string }
)

const most = 20
const firstLine = (text: string) => text.trim().split('\n', 1)[0].slice(0, 160)

export function isLookup(toolName: unknown): toolName is string {
    return typeof toolName === 'string' && /^(memory[._]search|knowledge[._](search|read|write|link))$/.test(toolName)
}

/** The address a bot is given for a page: `/knowledge/{base}/{page}`. */
export function pagePlace(link: unknown): PagePlace | undefined {
    if (typeof link !== 'string') return
    const [start, root, base, page, more] = link.split('/')
    if (start === '' && root === 'knowledge' && validId(base) && validId(page) && more === undefined) return { base, page }
}

/** Undefined when the answer cannot be shown, so the tool keeps its ordinary line. */
export function readLookup(toolCallId: string, toolName: string, answer: unknown, given?: unknown): Lookup | undefined {
    const result = record(typeof answer === 'string' ? decode(answer) : answer)
    const query = [result.query, record(typeof given === 'string' ? decode(given) : given).query]
        .find(words => typeof words === 'string') as string | undefined
    const problem = typeof result.error === 'string' ? result.error : undefined
    const results = Array.isArray(result.results) ? result.results.slice(0, most).map(record) : undefined
    if (/^memory/.test(toolName)) {
        if (!results && !problem) return
        return { toolCallId, kind: 'passages', query: firstLine(query ?? ''), passages: (results ?? []).flatMap(passage), problem }
    }
    if (problem) return
    if (/search$/.test(toolName)) {
        return results && { toolCallId, kind: 'pages', query: firstLine(query ?? ''), pages: results.flatMap(page) }
    }
    const [found] = page(result)
    if (!found) return
    const verb = /read$/.test(toolName) ? 'Read' : /link$/.test(toolName) ? 'Linked'
        : result.saved === 'created' ? 'Created' : 'Changed'
    return {
        toolCallId, kind: 'page', verb, page: found,
        ...(verb !== 'Read' && validId(result.change_id) && { change: result.change_id }),
    }
}

function passage(row: Record<string, unknown>): Passage[] {
    const { text, at, thread_id: thread, message_id: id } = row
    if (typeof text !== 'string' || typeof at !== 'string') return []
    return [{ text: firstLine(text), at, ...(validId(thread) && validId(id) && { message: { thread, id } }) }]
}

function page(row: Record<string, unknown>): LookedUpPage[] {
    const place = pagePlace(row.link)
    return place && typeof row.title === 'string' ? [{ ...place, title: firstLine(row.title) }] : []
}

export function lookupTitle(item: Lookup) {
    if (item.kind === 'page') return `${item.verb} ${item.page.title}`
    const words = item.query && ` for "${item.query}"`
    if (item.kind === 'passages') return 'Searched past conversations' + words
    if (!item.pages.length) return 'No page found' + words
    return `Found ${item.pages.length} ${item.pages.length === 1 ? 'page' : 'pages'}` + words
}

/** Puts what a tool answered on the message that called it, in place of the tool's name. */
export function attachLookups(messages: Message[], raw: unknown[]) {
    const answers = new Map<string, { run?: string; result: unknown }>()
    raw.forEach((row, index) => {
        const { role, runId: run, withheld } = messages[index]
        if (withheld || role !== 'tool') return
        for (const part of partsOf(row))
            if (part.kind === 'tool_result' && validId(part.toolCallId)) answers.set(part.toolCallId, { run, result: part.result })
    })
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'assistant') return
        for (const { kind, toolName, toolCallId, arguments: given } of partsOf(row)) {
            if (kind !== 'tool_call' || !isLookup(toolName) || !validId(toolCallId)) continue
            const answer = answers.get(toolCallId)
            const found = answer?.run === message.runId && answer
                ? readLookup(toolCallId, toolName, answer.result, given) : undefined
            const position = message.tools.indexOf(toolName)
            if (!found || position < 0) continue
            message.lookups = [...message.lookups ?? [], found]
            message.tools.splice(position, 1)
        }
    })
}

function partsOf(row: unknown) {
    const { parts } = record(row)
    return Array.isArray(parts) ? parts.map(record) : []
}
