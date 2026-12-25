// The bots and skills named in a draft. Each is a structured reference beside the text, so the server never
// searches a message for names. Offsets are UTF-16 units, which is what the server reads.

import type { Bot } from './client.ts'
import type { BotSkill } from './skills.ts'

export type Choice = Bot | BotSkill
export function choiceDetail(item: Choice) {
    return 'handle' in item ? item.purpose || item.handle : item.description
}

export function choiceLabel(items: Choice[], index: number) {
    const item = items[index]
    const kind = 'handle' in item ? 'Bot' : 'Skill'
    return `${kind} ${item.name}, ${choiceDetail(item)}, ${index + 1} of ${items.length}`
}

// Older drafts have no kind and hold skills only.
export type ReferenceMark = { kind?: 'bot'; id: string; name: string; start: number }
/** The word being typed after @. A paste inside it can filter the list, but never selects a name. */
type Word = { at: number; caret: number; end: number; pasted: boolean }
export type Draft = { text: string; marks: ReferenceMark[]; word?: Word }

export const emptyDraft: Draft = { text: '', marks: [] }

const inName = /^[\p{L}\p{M}\p{N}\p{Extended_Pictographic}\p{Emoji_Modifier}\u200d_-]*$/u
const joins = /[\p{L}\p{M}\p{N}\p{Emoji_Modifier}\u200d_-]/u

function joinsAt(text: string, offset: number) {
    const point = text.codePointAt(offset)
    return point !== undefined && joins.test(String.fromCodePoint(point))
}

function end(mark: ReferenceMark) {
    return mark.start + mark.name.length + 1
}

/** Marks that still sit on their own whole name. Everything else is plain text. */
export function standing(text: string, marks: ReferenceMark[]) {
    const kept = marks.filter(mark => text.startsWith('@' + mark.name, mark.start) &&
        startsWord(text, mark.start) && !joinsAt(text, end(mark)))
    return kept.length === marks.length ? marks : kept
}

function startsWord(text: string, at: number) {
    const last = at - 1
    return at === 0 || !joinsAt(text, /[\udc00-\udfff]/.test(text.charAt(last)) ? last - 1 : last)
}

export type Selection = { start: number; end: number; backspace?: boolean; replacedStart?: number }

/** An iOS multiline field can report the collapsed selection before an identical paste. */
export function selected(previous: Selection | undefined, next: Selection): Selection {
    if (previous && previous.start < previous.end && next.start === next.end && next.end === previous.end)
        return { ...next, replacedStart: previous.start }
    return next
}

function difference(before: string, after: string, selection?: Selection) {
    // The same name can occur both as a choice and as plain text. Prefer the actual edit range.
    if (selection) {
        const { end } = selection
        const start = before === after ? selection.replacedStart ?? selection.start : selection.start
        const deleted = before.length - after.length
        // Equal characters on either side of the caret can hide which key was pressed.
        // Without a Backspace event, preserve a mention next to repeated spaces.
        if (start === end && deleted > 0 && !selection.backspace &&
            before.slice(0, start) + before.slice(start + deleted) === after)
            return { at: start, removed: deleted, added: '' }
        if (start === end && deleted > 0 && start >= deleted &&
            before.slice(0, start - deleted) + before.slice(start) === after)
            return { at: start - deleted, removed: deleted, added: '' }
        const stop = after.length - (before.length - end)
        if (start <= stop && after.startsWith(before.slice(0, start)) && after.endsWith(before.slice(end)))
            return { at: start, removed: end - start, added: after.slice(start, stop) }
    }
    const shared = Math.min(before.length, after.length)
    let at = 0
    while (at < shared && before[at] === after[at]) at++
    let tail = 0
    while (tail < shared - at && before[before.length - 1 - tail] === after[after.length - 1 - tail]) tail++
    return { at, removed: before.length - at - tail, added: after.slice(at, after.length - tail) }
}

function moved(draft: Draft, next: string, edit = difference(draft.text, next)) {
    const { at, removed, added } = edit
    const shift = added.length - removed
    if (!shift && !added) return draft.marks
    let changed = false
    const marks = draft.marks.flatMap(mark => {
        if (at >= end(mark)) return [mark]
        changed = true
        return at + removed <= mark.start ? [{ ...mark, start: mark.start + shift }] : []
    })
    return standing(next, changed ? marks : draft.marks)
}

/** New text from anywhere but the keyboard: a shared file, a recording, a restored draft. */
export function replaceText(draft: Draft, next: string): Draft {
    return { text: next, marks: moved(draft, next) }
}

/** One edit by the person. A caret is returned only when the text differs from what they typed. */
export function typeText(draft: Draft, next: string, skills: BotSkill[], composing = false, bots: Bot[] | null = [], selection?: Selection): Draft & { caret?: number } {
    const edit = difference(draft.text, next, selection)
    const stop = edit.at + edit.removed
    // A keyboard may remove several UTF-16 units for one grapheme. Range edits are plain edits.
    const backward = !selection || (selection.start === stop && selection.end === stop)
    const erased = backward && !edit.added && edit.removed > 0 && draft.marks.find(mark =>
        (end(mark) === stop && edit.at >= mark.start && (edit.removed === 1 || mark.kind === 'bot')) ||
        (mark.kind === 'bot' && end(mark) === edit.at && draft.text.slice(edit.at, stop) === ' '))
    if (erased) {
        const text = draft.text.slice(0, erased.start) + draft.text.slice(stop)
        return { text, marks: moved(draft, text, { at: erased.start, removed: stop - erased.start, added: '' }), caret: erased.start }
    }
    const marks = moved(draft, next, edit)
    const caret = edit.at + edit.added.length
    if (edit.added === '@' && !composing && startsWord(next, edit.at))
        return { text: next, marks, word: { at: edit.at, caret, end: caret, pasted: false } }
    const word = draft.word
    if (!word || edit.at <= word.at) return { text: next, marks }
    const pasted = word.pasted || edit.added.length > 1
    const query = next.slice(word.at + 1, caret)
    const name = next.slice(word.at + 1, caret - 1)
    const exact = !pasted && !composing && edit.added === ' ' && skills.find(skill => skill.name === name)
    // A later word may not match until a combining accent arrives or a typo is erased.
    // Until the roster arrives, keep the query on this line, including punctuation and input method suggestions.
    const matching = bots === null ? !/[\r\n]/.test(query) : bots.some(bot => matches(bot, folded(query)))
    if (!exact && (inName.test(edit.added) || (query && matching)))
        return { text: next, marks, word: { at: word.at, caret, end: caret + Math.max(0, word.end - stop), pasted } }
    if (!exact) return { text: next, marks }
    return { text: next, marks: inOrder([...marks, { id: exact.id, name, start: word.at }]) }
}

/** The list closes when the caret leaves the word. */
export function moveCaret(draft: Draft, start: number, stop: number): Draft {
    const word = draft.word
    if (!word || (start === word.caret && stop === start)) return draft
    if (start === stop && start > word.at && (start <= word.end || inName.test(draft.text.slice(word.at + 1, start))))
        return { ...draft, word: { ...word, caret: start, end: Math.max(start, word.end) } }
    return closeList(draft)
}

export function closeList({ text, marks }: Draft): Draft {
    return { text, marks }
}

export function mentionable(bots: Bot[], current: string, space: string) {
    return bots.filter(bot => bot.status === 'active' && bot.id !== current && bot.id !== space)
}

export function mentionedBot(mark: ReferenceMark, bots: Bot[]) {
    return mark.kind === 'bot' ? bots.find(b => b.id === mark.id && b.status !== 'removed') : undefined
}

function folded(value: string) {
    // Uppercase keeps Greek sigma stable at the end of an unfinished query.
    return value.normalize('NFC').toUpperCase()
}

function matches(bot: Bot, query: string) {
    return folded(bot.name).includes(query) || folded(bot.handle.replace(/^@/, '')).includes(query)
}

/** Keep the kinds together, with prefix matches at the front of each group. */
export function choices(draft: Draft, skills: BotSkill[], bots: Bot[] = []): Choice[] {
    if (!draft.word) return []
    const query = folded(draft.text.slice(draft.word.at + 1, draft.word.caret))
    const first = (a: Choice, b: Choice) =>
        Number(folded(b.name).startsWith(query)) - Number(folded(a.name).startsWith(query))
    return [
        ...bots.filter(bot => matches(bot, query)).sort(first),
        ...skills.filter(skill => folded(skill.name).includes(query)).sort(first),
    ]
}

function markFor(choice: Choice, start: number): ReferenceMark {
    const mark = { id: choice.id, name: choice.name, start }
    return 'handle' in choice ? { ...mark, kind: 'bot' } : mark
}

// A query can include the whole request while waiting for the roster. After a caret move,
// finish the word being edited, but only take subsequent words that match the chosen name.
function replacementEnd({ text, marks }: Draft, { at, caret, end }: Pick<Word, 'at' | 'caret' | 'end'>, choice: Choice) {
    const name = folded(choice.name)
    // Inserting @ before an existing plain name should not write it twice.
    // Match normalized text but measure the replacement in the original UTF-16 units.
    const limit = Math.min(text.length, at + 1 + name.normalize('NFD').length)
    for (let full = caret + 1; full <= limit; full++) {
        if (!joinsAt(text, full) && folded(text.slice(at + 1, full)) === name &&
            !marks.some(mark => mark.start > at && mark.start < full)) return full
    }
    if (caret === end) return end
    const typed = text.slice(at + 1, end)
    let stop = caret
    if (joinsAt(text, caret - 1))
        stop += text.slice(caret, end).match(/^[\p{L}\p{M}\p{N}_-]*/u)?.[0].length ?? 0
    for (const part of typed.matchAll(/\S+/gu)) {
        const length = part.index + part[0].length
        if (at + 1 + length <= stop) continue
        const prefix = folded(typed.slice(0, length))
        if (!name.includes(prefix)) break
        stop = at + 1 + length
    }
    return stop
}

export function choose(draft: Draft, skill: Choice): Draft & { caret: number } {
    const word = draft.word ?? { at: draft.text.length, caret: draft.text.length, end: draft.text.length }
    const end = replacementEnd(draft, word, skill)
    const rest = draft.text.slice(end)
    const name = '@' + skill.name
    const space = /^\s/.test(rest) ? '' : ' '
    const text = draft.text.slice(0, word.at) + name + space + rest
    const range = { at: word.at, removed: end - word.at, added: name + space }
    const marks = inOrder([...moved(draft, text, range), markFor(skill, word.at)])
    return { text, marks: standing(text, marks), caret: word.at + name.length + (space || rest.startsWith(' ') ? 1 : 0) }
}

/** A message that was not accepted goes back in front of what was typed since. */
export function putBack(sent: Draft, since: Draft): Draft {
    if (!sent.text || !since.text) return closeList(sent.text ? sent : since)
    const shift = sent.text.length + 1
    return {
        text: sent.text + '\n' + since.text,
        marks: [...sent.marks, ...since.marks.map(mark => ({ ...mark, start: mark.start + shift }))],
    }
}

export function sameMarks(a: ReferenceMark[] = [], b: ReferenceMark[] = []) {
    return a.length === b.length && a.every((mark, i) =>
        mark.id === b[i].id && mark.kind === b[i].kind && mark.start === b[i].start && mark.name === b[i].name)
}

export function references(marks: ReferenceMark[]) {
    return marks.map(mark => ({ kind: mark.kind ?? 'skill' as const, id: mark.id, start: mark.start, length: mark.name.length + 1 }))
}

/** Marks read from a saved draft. Anything unreadable becomes plain text. */
export function readMarks(value: unknown): ReferenceMark[] {
    if (!Array.isArray(value)) return []
    return value.flatMap((item): ReferenceMark[] => item && typeof item.id === 'string' && typeof item.name === 'string' &&
        item.name && Number.isSafeInteger(item.start) && item.start >= 0
        && (item.kind === undefined || item.kind === 'bot')
        ? [{ id: item.id, name: item.name, start: item.start, ...(item.kind === 'bot' ? { kind: 'bot' as const } : {}) }] : [])
}

function inOrder(marks: ReferenceMark[]) {
    return marks.sort((a, b) => a.start - b.start)
}
