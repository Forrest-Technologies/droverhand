import test from 'node:test'
import assert from 'node:assert/strict'
import {
    choices, choose, closeList, emptyDraft, moveCaret, putBack, readMarks, references, replaceText, standing, typeText,
} from '../src/composerReferences.ts'
import { decode, encode } from '../src/parts.ts'
import { requireParts } from '../src/conversationDraft.ts'
import { projectMessage } from '../src/view.ts'

const report = { id: 'r', name: 'export-report', description: 'Exports the report.' }
const longer = { id: 'l', name: 'export-report-2', description: 'The other one.' }
const triage = { id: 't', name: 'triage', description: 'Sorts new issues.' }
const skills = [report, longer, triage]

// Types one character at a time at a caret, as a keyboard does.
function type(text, draft = emptyDraft, at = draft.text.length) {
    for (const letter of text) {
        draft = typeText(draft, draft.text.slice(0, at) + letter + draft.text.slice(at), skills)
        at += letter.length
    }
    return draft
}
function erase(draft, at = draft.text.length) {
    return typeText(draft, draft.text.slice(0, at - 1) + draft.text.slice(at), skills)
}
const named = draft => draft.marks.map(mark => draft.text.slice(mark.start, mark.start + mark.name.length + 1))

test('@ at the start of a word opens the list and typing filters it', () => {
    assert.deepEqual(choices(type('Use @'), skills), skills)
    assert.deepEqual(choices(type('Use @EXP'), skills), [report, longer])
    assert.deepEqual(choices(type('@report'), skills), [report, longer])
    assert.deepEqual(choices(type('(@tri'), skills), [triage])
    assert.deepEqual(choices(type('name@tri'), skills), [])
    assert.deepEqual(choices(type('@tri.'), skills), [])
    assert.deepEqual(choices(type('@none'), skills), [])
    // A name that begins with the word comes before one that only holds it.
    assert.deepEqual(choices(type('@t'), [report, triage]), [triage, report])
})

test('the list follows the caret, Escape closes it and composing never opens it', () => {
    const open = type('Use @tri')
    assert.equal(moveCaret(open, 8, 8), open)
    assert.deepEqual(choices(moveCaret(open, 6, 6), skills), [triage, report, longer])
    assert.equal(moveCaret(open, 2, 2).word, undefined)
    assert.equal(moveCaret(open, 5, 8).word, undefined)
    const closed = closeList(open)
    assert.equal(closed.text, 'Use @tri')
    assert.deepEqual(choices(type('a', closed), skills), [])
    assert.equal(typeText(emptyDraft, '@', skills, true).word, undefined)
})

test('choosing replaces the word and leaves a space to go on', () => {
    const chosen = choose(type('Use @exp'), report)
    assert.equal(chosen.text, 'Use @export-report ')
    assert.equal(chosen.caret, 'Use @export-report '.length)
    assert.deepEqual(references(chosen.marks), [{ kind: 'skill', id: 'r', start: 4, length: 14 }])
    const middle = choose(type('@tri', type('Use  now'), 4), triage)
    assert.equal(middle.text, 'Use @triage now')
    assert.deepEqual(named(middle), ['@triage'])
    const inside = choose(moveCaret(type('Use @tri now'.slice(0, 8)), 6, 6), triage)
    assert.equal(inside.text, 'Use @triage ')
})

test('a full name and a space select it when typed, and never when pasted', () => {
    assert.deepEqual(named(type('Use @export-report ')), ['@export-report'])
    assert.deepEqual(named(type('Use @export-report-2 ')), ['@export-report-2'])
    assert.deepEqual(named(type('Use @export-rep ')), [])
    assert.deepEqual(named(type('Use @Export-report ')), [])
    const pasted = typeText(emptyDraft, 'Use @export-report ', skills)
    assert.deepEqual([pasted.marks, pasted.word], [[], undefined])
    assert.deepEqual(named(type(' ', typeText(emptyDraft, '@export-report', skills))), [])
    // Pasting the rest of a word that was begun by hand is still a paste.
    const rest = typeText(type('@'), '@export-report', skills)
    assert.deepEqual(choices(rest, skills), [report, longer])
    assert.deepEqual(named(type(' ', rest)), [])
    assert.deepEqual(named(typeText(type('@triage'), '@triage ', skills, true)), [])
})

test('offsets survive edits, emoji and a second name', () => {
    let draft = choose(type('Use @exp'), report)
    draft = choose(type('and @tri', draft), triage)
    assert.deepEqual(named(draft), ['@export-report', '@triage'])
    draft = type('👩‍👩‍👧 ', draft, 0)
    assert.deepEqual(named(draft), ['@export-report', '@triage'])
    assert.equal(draft.marks[0].start, '👩‍👩‍👧 Use '.length)
    draft = typeText(draft, draft.text.replace(' and ', ' then please '), skills)
    assert.deepEqual(named(draft), ['@export-report', '@triage'])
    draft = replaceText(draft, draft.text + '\nMore from a recording')
    assert.deepEqual(named(draft), ['@export-report', '@triage'])
})

test('changing a name turns it into plain text', () => {
    const draft = choose(type('Use @exp'), report)
    const at = 'Use @export-report'.length
    assert.deepEqual(type('s', draft, at).marks, [])
    assert.deepEqual(type('x', draft, 8).marks, [])
    assert.deepEqual(type('a', draft, 4).marks, [])
    assert.deepEqual(named(type('.', draft, at)), ['@export-report'])
    assert.deepEqual(typeText(draft, '', skills).marks, [])
})

test('Backspace at the end of a name removes all of it', () => {
    const draft = choose(type('Use @exp'), report)
    const after = erase(erase(draft))
    assert.deepEqual([after.text, after.marks, after.caret], ['Use ', [], 4])
    const both = choose(type('or @tri', draft), triage)
    const first = erase(both, 'Use @export-report'.length)
    assert.equal(first.text, 'Use  or @triage ')
    assert.deepEqual(named(first), ['@triage'])
    assert.equal(erase(type('Use @triag')).text, 'Use @tria')
})

test('a refused message goes back in front of what was typed since', () => {
    const sent = choose(type('@tri'), triage)
    const since = choose(type('Then @exp'), report)
    const back = putBack(sent, since)
    assert.equal(back.text, '@triage \nThen @export-report ')
    assert.deepEqual(named(back), ['@triage', '@export-report'])
    assert.deepEqual(putBack(sent, emptyDraft).marks, sent.marks)
    assert.deepEqual(putBack(emptyDraft, since).text, since.text)
})

test('a saved draft keeps its names, and only where they still stand', () => {
    const draft = choose(type('Use @exp'), report)
    const raw = encode({ files: [], skills: draft.marks })
    assert.deepEqual(decode(raw).skills, draft.marks)
    assert.deepEqual(requireParts(raw).skills, draft.marks)
    assert.equal(encode({ files: [], skills: [] }), '')
    assert.deepEqual(standing(draft.text, draft.marks), draft.marks)
    assert.deepEqual(standing('Something else', draft.marks), [])
    assert.deepEqual(readMarks([{ id: 'r', name: 'a', start: -1 }, null, { id: 1 }, draft.marks[0]]), draft.marks)
    assert.deepEqual(readMarks('broken'), [])
})

test('a sent message shows the name in the words and says where it is', () => {
    const base = { id: 'm', role: 'user', createdAt: '2026-12-22T10:00:00Z', position: 1 }
    const message = projectMessage({ ...base, parts: [
        { kind: 'text', text: '👍 Use ' },
        { kind: 'skill_reference', skillReference: { skillId: 'r', name: 'export-report' } },
        { kind: 'text', text: ' now' },
    ] }, 'owner')
    assert.equal(message.text, '👍 Use @export-report now')
    assert.deepEqual(message.skills, [{ id: 'r', name: 'export-report', start: 7 }])
    assert.equal(projectMessage({ ...base, parts: [{ kind: 'text', text: '@export-report' }] }, 'owner').skills, undefined)
})

test('a skill the bot read is named, and other tools keep their own name', () => {
    const call = (toolName, given) => ({ kind: 'tool_call', toolName, arguments: given })
    const message = projectMessage({ id: 'm', role: 'assistant', createdAt: '2026-12-22T10:00:00Z', position: 2, parts: [
        call('skill_load', '{"name":"@export-report"}'), call('skill_load', 'broken'), call('web.search', '{"name":"x"}'),
    ] }, 'owner')
    assert.deepEqual(message.tools, ['Read the skill "export-report"', 'Read a skill', 'web.search'])
})
