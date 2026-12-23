// The skills named in a draft. Each is a structured reference beside the text, so the server never
// searches a message for names. Offsets are UTF-16 units, which is what the server reads.

import type { BotSkill } from './skills.ts'

export type SkillMark = { id: string; name: string; start: number }
/** The word being typed after @. A paste inside it can filter the list, but never selects a name. */
type Word = { at: number; caret: number; pasted: boolean }
export type Draft = { text: string; marks: SkillMark[]; word?: Word }

export const emptyDraft: Draft = { text: '', marks: [] }

const inName = /^[a-z0-9-]*$/i
const joins = /[\p{L}\p{N}_-]/u

function end(mark: SkillMark) {
    return mark.start + mark.name.length + 1
}

/** Marks that still sit on their own whole name. Everything else is plain text. */
export function standing(text: string, marks: SkillMark[]) {
    const kept = marks.filter(mark => text.startsWith('@' + mark.name, mark.start) &&
        startsWord(text, mark.start) && !joins.test(text.charAt(end(mark))))
    return kept.length === marks.length ? marks : kept
}

function startsWord(text: string, at: number) {
    return at === 0 || !joins.test(text.charAt(at - 1))
}

function difference(before: string, after: string) {
    const shared = Math.min(before.length, after.length)
    let at = 0
    while (at < shared && before[at] === after[at]) at++
    let tail = 0
    while (tail < shared - at && before[before.length - 1 - tail] === after[after.length - 1 - tail]) tail++
    return { at, removed: before.length - at - tail, added: after.slice(at, after.length - tail) }
}

function moved(draft: Draft, next: string) {
    const { at, removed, added } = difference(draft.text, next)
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
export function typeText(draft: Draft, next: string, skills: BotSkill[], composing = false): Draft & { caret?: number } {
    const edit = difference(draft.text, next)
    const erased = !edit.added && edit.removed === 1 && draft.marks.find(mark => end(mark) === edit.at + 1)
    if (erased) {
        const text = draft.text.slice(0, erased.start) + draft.text.slice(end(erased))
        return { ...replaceText({ ...draft, marks: draft.marks.filter(mark => mark !== erased) }, text), caret: erased.start }
    }
    const marks = moved(draft, next)
    const caret = edit.at + edit.added.length
    if (edit.added === '@' && !composing && startsWord(next, edit.at))
        return { text: next, marks, word: { at: edit.at, caret, pasted: false } }
    const word = draft.word
    if (!word || edit.at <= word.at) return { text: next, marks }
    const pasted = word.pasted || edit.added.length > 1
    if (inName.test(next.slice(word.at + 1, caret))) return { text: next, marks, word: { at: word.at, caret, pasted } }
    const name = next.slice(word.at + 1, caret - 1)
    const exact = !pasted && !composing && edit.added === ' ' && skills.find(skill => skill.name === name)
    if (!exact) return { text: next, marks }
    return { text: next, marks: inOrder([...marks, { id: exact.id, name, start: word.at }]) }
}

/** The list closes when the caret leaves the word. */
export function moveCaret(draft: Draft, start: number, stop: number): Draft {
    const word = draft.word
    if (!word || (start === word.caret && stop === start)) return draft
    if (start === stop && start > word.at && inName.test(draft.text.slice(word.at + 1, start)))
        return { ...draft, word: { ...word, caret: start } }
    return closeList(draft)
}

export function closeList({ text, marks }: Draft): Draft {
    return { text, marks }
}

/** The skills the word could mean, names that begin with it first. */
export function choices(draft: Draft, skills: BotSkill[]) {
    if (!draft.word) return []
    const query = draft.text.slice(draft.word.at + 1, draft.word.caret).toLowerCase()
    const found = skills.filter(skill => skill.name.includes(query))
    return [...found.filter(skill => skill.name.startsWith(query)), ...found.filter(skill => !skill.name.startsWith(query))]
}

export function choose(draft: Draft, skill: BotSkill): Draft & { caret: number } {
    const word = draft.word ?? { at: draft.text.length, caret: draft.text.length }
    const rest = draft.text.slice(word.caret).replace(/^[a-z0-9-]+/i, '')
    const name = '@' + skill.name
    const space = /^\s/.test(rest) ? '' : ' '
    const text = draft.text.slice(0, word.at) + name + space + rest
    const marks = inOrder([...moved(closeList(draft), text), { id: skill.id, name: skill.name, start: word.at }])
    return { text, marks: standing(text, marks), caret: word.at + name.length + 1 }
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

export function references(marks: SkillMark[]) {
    return marks.map(mark => ({ kind: 'skill' as const, id: mark.id, start: mark.start, length: mark.name.length + 1 }))
}

/** Marks read from a saved draft. Anything unreadable becomes plain text. */
export function readMarks(value: unknown): SkillMark[] {
    if (!Array.isArray(value)) return []
    return value.flatMap((item): SkillMark[] => item && typeof item.id === 'string' && typeof item.name === 'string' &&
        item.name && Number.isSafeInteger(item.start) && item.start >= 0
        ? [{ id: item.id, name: item.name, start: item.start }] : [])
}

function inOrder(marks: SkillMark[]) {
    return marks.sort((a, b) => a.start - b.start)
}
