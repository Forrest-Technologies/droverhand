// The model's arguments are never a card. Only a matching stored tool result can offer a choice.
import type { ReplyLink } from './ReplyLinks'
import { isUuid } from './chatCards.ts'

type Field = {
    name: string
    label: string
    type: 'text' | 'number' | 'date' | 'choice'
    required: boolean
    min?: number
    max?: number
    options?: string[]
}

type State = { label: string; state: string }
type Entry = { label: string; value?: string; link?: ReplyLink }
type Display =
    | { kind: 'checklist'; items: State[] }
    | { kind: 'table'; columns: string[]; rows: string[][] }
    | { kind: 'board'; figures: (Entry & { state?: string })[]; states: State[]; rows: Entry[] }

export type Question =
    | { kind: 'choices' | 'replies'; options: string[]; multiple: boolean }
    | { kind: 'form'; fields: Field[] }

export type AgentCard = {
    toolCallId: string
    title: string
    text?: string
    content: Display | Question | { kind: 'fallback' }
}

export type CardAnswer = {
    toolCallId: string
    choices?: number[]
    text?: string
    values?: Record<string, string>
    otherFields?: string[]
}

export type Draft = {
    selected: number[]
    other?: string
    fields: Map<string, { value: string; other?: boolean }>
}

export function record(value: unknown): Record<string, unknown> {
    return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

export function decode(value: unknown): unknown {
    if (typeof value !== 'string') return
    try {
        return JSON.parse(value)
    } catch {
        return undefined
    }
}

export function validId(value: unknown): value is string {
    return typeof value === 'string' && isUuid(value)
}

function check(ok: unknown): asserts ok {
    if (!ok) throw new Error('Check the fields on this card.')
}

function plain(value: unknown, max: number, empty = false) {
    check(typeof value === 'string' && value.length <= max && (empty || value.trim()))
    check(!/[\p{Cc}\p{Cs}\p{Cf}]/u.test(value.replaceAll('\u200d', '')))
    return value
}

// These are rendering bounds, independent of the server's configurable storage limits.
function list(value: unknown, minimum = 1): unknown[] {
    check(Array.isArray(value) && value.length >= minimum && value.length <= 100)
    return value
}

function options(value: unknown, length = 120) {
    const values = list(value, 2).map(item => plain(item, length))
    check(new Set(values.map(item => item.trim().toLowerCase())).size === values.length)
    return values
}

const fieldName = /^[a-z][a-z0-9_]{0,31}$/

function field(raw: unknown): Field {
    const { name, label, type, required, min, max, options: choices } = record(raw)
    check(typeof name === 'string' && fieldName.test(name))
    check(type === 'choice' || type === 'text' || type === 'number' || type === 'date')
    check(required == null || typeof required === 'boolean')
    const result: Field = { name, type, label: plain(label, 60), required: required === true }
    check(!/password|token|secret|key/i.test(result.label))
    if (type === 'choice') result.options = options(choices)
    if (type === 'number') {
        if (min != null) {
            check(typeof min === 'number' && Number.isFinite(min))
            result.min = min
        }
        if (max != null) {
            check(typeof max === 'number' && Number.isFinite(max))
            result.max = max
        }
        check(result.min == null || result.max == null || result.min <= result.max)
    }
    return result
}

function boardState(value: unknown) {
    check(value === 'ok' || value === 'attention' || value === 'failed' || value === 'unknown')
    return value
}

function entry(raw: unknown): Entry {
    const { label, value, link } = record(raw)
    const item: Entry = { label: plain(label, 80) }
    if (value != null) item.value = plain(value, 40, true)
    if (typeof link === 'string' && link.length <= 2000 &&
        /^https:\/\/[a-z0-9.\[\]:-]+(?:[/?#]|$)/i.test(link) && !/[\s\\\p{Cc}\p{Cf}]/u.test(link)) {
        try {
            const url = new URL(link)
            if (url.host && url.port !== '0' && !url.username && !url.password)
                item.link = { title: item.label, address: url.href, site: url.host }
        } catch {
            // Leave the row readable even when its address is unusable.
        }
    }
    return item
}

function content(data: Record<string, unknown>): Display | Question {
    const { kind, multiple } = data
    if (kind === 'choices' || kind === 'replies') {
        check(multiple == null || typeof multiple === 'boolean')
        return { kind, options: options(data[kind], kind === 'choices' ? 120 : 40),
            multiple: kind === 'choices' && multiple === true }
    }
    if (kind === 'form') {
        const fields = list(data.fields).map(field)
        check(new Set(fields.map(item => item.name)).size === fields.length)
        return { kind, fields }
    }
    if (kind === 'table') {
        const columns = list(data.columns).map(item => plain(item, 60))
        const rows = list(data.rows).map(row => {
            const cells = list(row)
            check(cells.length === columns.length)
            return cells.map(item => plain(item, 200, true))
        })
        return { kind, columns, rows }
    }
    if (kind === 'checklist') {
        const items = list(data.items).map(raw => {
            const { label, state } = record(raw)
            check(state === 'to_do' || state === 'doing' || state === 'done' || state === 'failed')
            return { label: plain(label, 120), state }
        })
        return { kind, items }
    }
    check(kind === 'board')
    const figures = list(data.figures).map(raw => {
        const { label, state, value } = record(raw)
        return { label: plain(label, 40), value: plain(value, 16), state: state == null ? undefined : boardState(state) }
    })
    const states = list(data.states ?? [], 0).map(raw => {
        const { label, state } = record(raw)
        return { label: plain(label, 40), state: boardState(state) }
    })
    return { kind, figures, states, rows: list(data.rows ?? [], 0).map(entry) }
}

export function readCard(toolCallId: string, result: unknown): AgentCard {
    const data = record(decode(result))
    try {
        check(typeof result === 'string' && result.length <= 65536 && validId(toolCallId))
        const title = plain(data.title, 200)
        const text = data.text
        if (text != null) {
            check(typeof text === 'string' && text.length <= 500)
            plain(text.replace(/[\n\r]/g, ''), 500, true)
        }
        return { toolCallId, title, text: text || undefined, content: content(data) }
    } catch {
        const words = [data.fallback, data.title].find(v => typeof v === 'string' && v.trim())
        const title = typeof words === 'string'
            ? words.slice(0, 16384).replace(/[\u202a-\u202e\u2066-\u2069]/g, '')
            : 'This card couldn’t be displayed. Ask the bot for a text reply.'
        return { toolCallId, title, content: { kind: 'fallback' } }
    }
}

function validDate(value: string) {
    if (!/^\d{4}-\d\d-\d\d$/.test(value) || value.startsWith('0000')) return false
    const date = new Date(value + 'T00:00:00Z')
    return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

export function prepareAnswer(toolCallId: string, question: Question, draft: Draft): CardAnswer | string {
    if (question.kind !== 'form') {
        const choices = draft.selected
        const text = draft.other?.trim()
        if (draft.other != null && (!text || question.kind === 'replies')) return 'Write your answer.'
        const count = choices.length + (text ? 1 : 0)
        if (!count || (!question.multiple && count !== 1) ||
            choices.some(index => !Number.isInteger(index) || index < 0 || index >= question.options.length))
            return 'Choose an answer.'
        return text ? { toolCallId, choices, text } : { toolCallId, choices }
    }
    const values: [string, string][] = []
    const otherFields: string[] = []
    for (const f of question.fields) {
        const input = draft.fields.get(f.name)
        const value = f.type === 'choice' && !input?.other ? input?.value : input?.value.trim()
        if (!value) {
            if (f.required || input?.other) return 'Enter a value for “' + f.label + '”.'
            continue
        }
        if (f.type === 'date' && !validDate(value)) return 'Use YYYY-MM-DD for “' + f.label + '”.'
        if (f.type === 'number') {
            const n = Number(value)
            if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value) || !Number.isFinite(n) ||
                (f.min != null && n < f.min) || (f.max != null && n > f.max))
                return 'Check the number for “' + f.label + '”.'
        }
        if (f.type === 'choice') {
            if (input?.other) otherFields.push(f.name)
            else if (!f.options?.includes(value)) return 'Choose an option for “' + f.label + '”.'
        }
        values.push([f.name, value])
    }
    if (!values.length) return 'Fill in at least one field.'
    return { toolCallId, values: Object.fromEntries(values), otherFields }
}

export function answerBody(raw: unknown): CardAnswer {
    const { toolCallId, choices, text, values, otherFields } = record(raw)
    check(validId(toolCallId))
    if (values != null) {
        check(choices == null && text == null)
        const fields = Object.entries(record(values))
        check(fields.length && fields.every((pair): pair is [string, string] => fieldName.test(pair[0]) &&
            typeof pair[1] === 'string' && !!pair[1].trim() && !/[\p{Cc}\p{Cs}]/u.test(pair[1])))
        const other = list(otherFields ?? [], 0).map(key => {
            check(typeof key === 'string' && Object.hasOwn(values, key))
            return key
        })
        check(new Set(other).size === other.length)
        return { toolCallId, values: Object.fromEntries(fields), otherFields: other }
    }
    const indexes = list(choices ?? [], 0).map(index => {
        check(typeof index === 'number' && Number.isSafeInteger(index) && index >= 0)
        return index
    })
    check(new Set(indexes).size === indexes.length)
    if (text != null) {
        check(typeof text === 'string' && text.trim() && !/[\p{Cc}\p{Cs}]/u.test(text.replace(/[\r\n]/g, '')))
        return { toolCallId, choices: indexes, text }
    }
    check(indexes.length)
    return { toolCallId, choices: indexes }
}
