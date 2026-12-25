import test from 'node:test'
import assert from 'node:assert/strict'
import {
    choiceLabel, choices, choose, closeList, emptyDraft, mentionable, moveCaret, putBack, readMarks, references, replaceText, sameMarks, selected, standing, typeText,
} from '../src/composerReferences.ts'
import { gtkCaret, gtkSelection } from '../src/gtkOffsets.ts'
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

const scout = { id: 'scout', name: 'Café Scout 🌱', handle: '@trails', status: 'active' }
test('the picker groups active peers by name and handle and keeps the current bot and host out', () => {
    const peer = { ...scout, id: 'other', name: 'The Café', handle: 'other' }
    const bots = mentionable([peer, scout, { ...scout, id: 'paused', status: 'paused' },
        { ...scout, id: 'removed', status: 'removed' }, { ...scout, id: 'me' }, { ...scout, id: 'space' }], 'me', 'space')
    assert.deepEqual(choices(type('@'), skills, bots), [peer, scout, ...skills])
    assert.deepEqual(choices(type('@CAFÉ'), skills, bots), [scout, peer])
    assert.deepEqual(choices(type('@Cafe\u0301'), skills, bots), [scout, peer])
    assert.equal(choose(type('@Cafe\u0301'), scout).text, '@' + scout.name + ' ')
    assert.deepEqual(choices(type('@trail'), skills, bots), [scout])
    const word = typeText(type('@Café'), '@Café S', [], false, bots)
    assert.deepEqual(choices(word, [], bots), [scout])
    assert.deepEqual(choices(type('@🌱'), [], bots), [scout])
    assert.deepEqual(choices(type('@'), [], []), [])
})

test('bot and skill marks travel together as UTF-16 spans, with no mark for pasted names', () => {
    const prefix = '🌻 Ask '
    const bot = choose(type(prefix + '@'), scout)
    const mixed = choose(type('to use @exp', bot), report)
    const sent = references(mixed.marks)
    assert.deepEqual(sent, [
        { kind: 'bot', id: scout.id, start: prefix.length, length: ('@' + scout.name).length },
        { kind: 'skill', id: report.id, start: mixed.text.indexOf('@export'), length: '@export-report'.length },
    ])
    assert.deepEqual(references(decode(encode({ files: [], skills: mixed.marks })).skills), sent)
    assert.deepEqual(references(putBack(mixed, type('Still here')).marks), sent)
    const old = decode(JSON.stringify({ files: [], skills: [{ id: 't', name: 'triage', start: 0 }] }))
    assert.equal(references(old.skills)[0].kind, 'skill')
    assert.deepEqual(typeText(emptyDraft, bot.text, [], false, [scout]).marks, [])
    assert.deepEqual(typeText(type('@'), '@' + scout.name, [], false, [scout]).marks, [])
    assert.deepEqual(type('x', bot, prefix.length + 3).marks, [])
    assert.equal(erase(bot).text, prefix)
    const end = bot.text.trimEnd().length
    assert.equal(typeText(bot, bot.text.slice(0, end - 2) + ' ', []).text, prefix + ' ')
})

test('editing a multiword query, backspacing a flag and deleting the first of two identical names', () => {
    const open = typeText(type('@'), '@' + scout.name, [], false, [scout])
    assert.equal(choose(moveCaret(open, 3, 3), scout).text, '@' + scout.name + ' ')
    const middle = choose(type('@', type('Read  now'), 5), scout)
    assert.equal(erase(middle, middle.caret).text, 'Read now')
    const flag = choose(type('@'), { ...scout, name: 'Scout 🇺🇸' })
    assert.equal(typeText(flag, '@Scout  ', []).text, ' ')
    const first = choose(type('@'), scout)
    const both = choose(type('@', first), scout)
    assert.deepEqual(erase(both, first.caret).marks, first.marks)
    const two = replaceText(first, both.text)
    assert.deepEqual(typeText(two, first.text, [], false, [], { start: 0, end: first.caret }).marks, [])
    const conflict = typeText(type('@triage'), '@triage ', skills, false, [{ ...scout, name: 'Triage officer' }])
    assert.deepEqual(named(conflict), ['@triage'])
})

test('recovery distinguishes plain text, skills and different bots with identical names', async () => {
    const { matchingSend, sendDigest } = await import('../src/conversationDraft.ts')
    const { text, marks } = choose(type('@'), scout)
    const refs = references(marks)
    assert.equal(sameMarks(marks, undefined), false)
    assert.equal(sameMarks(marks, [{ ...marks[0], id: 'other' }]), false)
    assert.equal(sameMarks(marks, readMarks(marks)), true)
    const mark = { digest: sendDigest(text, [], undefined, refs), startedAt: 0 }
    const message = { text, role: 'user', owned: true, files: [], createdAt: new Date(1).toISOString(), skills: marks }
    assert.equal(matchingSend([message], mark, text, [], undefined, refs), message)
    assert.equal(matchingSend([message], mark, text, []), undefined)
    for (const skills of [[], [{ ...marks[0], id: 'other' }], [{ ...marks[0], kind: undefined }]])
        assert.equal(matchingSend([{ ...message, skills }], mark, text, [], undefined, refs), undefined)
})

test('Backspace handles a final grapheme, but deleting a selection changes only that range', () => {
    for (const suffix of ['e\u0301', '5️⃣', '🧑🏽‍🚀']) {
        const draft = choose(type('@'), { ...scout, name: 'Shop ' + suffix })
        const at = draft.caret - 1
        assert.equal(typeText(draft, '@Shop  ', [], false, [], { start: at, end: at }).text, ' ')
        const range = typeText(draft, draft.text.trimEnd(), [], false, [], { start: at, end: at + 1 })
        assert.equal(range.text, draft.text.trimEnd())
        assert.deepEqual(range.marks, draft.marks)
    }
})

test('extending the last grapheme or joining a supplementary letter drops the bot mark', () => {
    for (const [name, suffix] of [['Cafe', '\u0301'], ['Pilot 🧑', '🏽‍🚀'], ['Sam', '𐐀']]) {
        const draft = choose(type('@'), { ...scout, name })
        assert.deepEqual(typeText(draft, '@' + name + suffix + ' ', []).marks, [])
    }
    assert.equal(type('𐐀@').word, undefined)
})

test('forward Delete never acts like Backspace at the end of a chosen name', () => {
    const draft = choose(type('@'), { ...scout, name: 'Bot' })
    const changed = typeText(draft, '@Bo ', [], false, [], { start: 3, end: 3 })
    assert.deepEqual(changed, { text: '@Bo ', marks: [] })
    assert.equal(typeText(draft, '@Bot', [], false, [], { start: 4, end: 4 }).text, '@Bot')
    assert.equal(typeText(draft, '@Bo ', [], false, [], { start: 4, end: 4 }).text, ' ')
})

test('Delete between identical spaces preserves the chosen name, while Backspace erases it', () => {
    const draft = choose(type('@', type('  now'), 0), { ...scout, name: 'Bill' })
    const caret = { start: 6, end: 6 }
    const next = typeText(draft, '@Bill now', [], false, [], caret)
    assert.equal(next.text, '@Bill now')
    assert.deepEqual(next.marks, draft.marks)
    assert.equal(typeText(draft, '@Bill now', [], false, [], { ...caret, backspace: true }).text, ' now')
})

test('a lost response still matches renamed recipients, including later marks at new offsets', async () => {
    const { matchingSend, sendDigest } = await import('../src/conversationDraft.ts')
    const sent = choose(type('use @', choose(type('@'), scout)), report)
    const renamed = choose(type('use @', choose(type('@'), { ...scout, name: 'Scout' })), report)
    const refs = references(sent.marks)
    const mark = { digest: sendDigest(sent.text, [], undefined, refs), startedAt: 0 }
    const message = { text: renamed.text, role: 'user', owned: true, files: [], createdAt: new Date(1).toISOString(), skills: renamed.marks }
    assert.equal(matchingSend([message], mark, sent.text, [], undefined, refs), message)
    assert.equal(matchingSend([{ ...message, text: message.text + '?' }], mark, sent.text, [], undefined, refs), undefined)
})

test('a name containing another marked name cannot steal its span', () => {
    const original = choose(type('@'), { ...scout, name: 'Scout' })
    const opened = typeText(original, '@' + original.text, [], false, [], { start: 0, end: 0 })
    const both = choose(opened, { ...scout, name: '@Scout', id: 'another' })
    assert.deepEqual(references(both.marks), [
        { kind: 'bot', id: 'another', start: 0, length: 7 },
        { kind: 'bot', id: scout.id, start: 8, length: 6 },
    ])
})

test('choosing before a line break keeps the caret and Backspace on this line', () => {
    for (const separator of ['\n', '\t', '\u00a0']) {
        const rest = separator + 'more'
        const picked = choose(type('@', type(rest), 0), scout)
        const at = picked.caret
        assert.equal(picked.text.slice(at), rest)
        assert.equal(typeText(picked, picked.text.slice(0, at - 2) + rest, [], false, [],
            { start: at, end: at, backspace: true }).text, rest)
    }
})

test('the second word stays open while composing its accent or correcting a typo', () => {
    const bot = { ...scout, name: 'North Café' }
    let draft = emptyDraft
    for (const letter of '@North Cafe') draft = typeText(draft, draft.text + letter, [], false, [bot])
    assert.deepEqual(choices(draft, [], [bot]), [])
    draft = typeText(draft, draft.text + '\u0301', [], false, [bot])
    assert.deepEqual(choices(draft, [], [bot]), [bot])
    const typo = typeText(draft, draft.text + 'x', [], false, [bot])
    assert.deepEqual(choices(erase(typo), [], [bot]), [bot])
})

test('a pending roster keeps the space in a name and replacing identical text removes the mark', () => {
    const bot = { id: 'peer', name: 'Sample archivist', handle: 'archivist' }
    let draft = emptyDraft
    for (const letter of '@Sample a') draft = typeText(draft, draft.text + letter, [], false, null)
    assert.deepEqual(choices(draft, [], [bot]), [bot])
    const marked = choose(draft, bot)
    const selection = { start: 0, end: marked.text.length - 1 }
    assert.deepEqual(typeText(marked, marked.text, [], false, [bot], selection).marks, [])
})

test('the roster can arrive after punctuation, a flag or an entire input method suggestion', () => {
    for (const input of [['🇨🇦'], [...'Dr. Scout'], ['Café 🌱']]) {
        const bot = { ...scout, name: input.join('') }
        let draft = type('@')
        for (const added of input) draft = typeText(draft, draft.text + added, [], false, null)
        assert.deepEqual(draft.marks, [])
        assert.deepEqual(choices(draft, [], [bot]), [bot])
    }
})

test('returning to an earlier query never eats the request after it', () => {
    const ann = { ...scout, name: 'Ann Marie', handle: 'ann' }
    let delayed = emptyDraft
    for (const letter of 'Ask @Ann Marie please') delayed = typeText(delayed, delayed.text + letter, [], false, null)
    assert.equal(choose(moveCaret(delayed, 8, 8), ann).text, 'Ask @Ann Marie please')
    for (const bots of [null, [ann]]) {
        const tail = bots ? ' please' : ' please check inventory today.'
        let draft = emptyDraft
        for (const letter of 'Ask @Ann' + tail) draft = typeText(draft, draft.text + letter, [], false, bots)
        for (const at of [6, 8, 9]) {
            const result = choose(moveCaret(draft, at, at), ann)
            assert.equal(result.text, 'Ask @Ann Marie' + tail)
            assert.equal(result.caret, 'Ask @Ann Marie '.length)
        }
    }
})

test('Android replacement drops a bot before a changed paste with the same prefix', () => {
    const chosen = choose(type('@'), scout)
    const end = chosen.text.length
    const replaced = typeText(chosen, chosen.text, [], false, [], { start: 0, end })
    const pasted = typeText(replaced, chosen.text + 'please', [], false, [], { start: end, end })
    assert.equal(pasted.text, chosen.text + 'please')
    assert.deepEqual(pasted.marks, [])
})

test('Backspace at the programmed caret needs no selection event after a pick', () => {
    const picked = choose(type('@'), scout)
    const caret = { start: picked.caret, end: picked.caret, backspace: true }
    const erased = typeText(picked, picked.text.slice(0, -1), [], false, [scout], caret)
    assert.equal(erased.text, '')
    assert.deepEqual(erased.marks, [])
})

test('an identical paste can report the collapsed caret first without mistaking a move for a paste', () => {
    const picked = choose(type('@'), scout)
    const end = picked.text.length - 1
    const cursor = selected({ start: 0, end }, { start: end, end })
    assert.deepEqual(typeText(picked, picked.text, [], false, [], cursor).marks, [])
    const moved = selected(cursor, { start: end + 1, end: end + 1 })
    assert.deepEqual(typeText(picked, picked.text + 'please', [], false, [], moved).marks, picked.marks)
    assert.deepEqual(typeText(picked, picked.text.trimEnd() + '! ', [], false, [], cursor).marks, picked.marks)
})

test('inserting @ before a written name consumes just that name and leaves unrelated words', () => {
    for (const item of [report, scout]) {
        const text = 'Ask ' + item.name + ' please'
        const open = type('@', { text, marks: [] }, 4)
        assert.equal(choose(open, item).text, 'Ask @' + item.name + ' please')
        const other = type('@', { text: 'Ask ' + item.name + 's please', marks: [] }, 4)
        assert.equal(choose(other, item).text, 'Ask @' + item.name + ' ' + item.name + 's please')
    }
})

test('a Greek prefix stays visible through sigma and a decomposed name keeps its source offsets', () => {
    const bot = { ...scout, name: 'ΜΟΥΣΙΚΗ', handle: 'music' }
    for (const name of [bot.name, 'μουσική'.slice(0, 6), 'Μους']) {
        let draft = type('@')
        for (const letter of name) {
            draft = typeText(draft, draft.text + letter, [], false, [bot])
            assert.deepEqual(choices(draft, [], [bot]), [bot])
        }
    }
    const text = scout.name.normalize('NFD') + ' please'
    const picked = choose(type('@', { text, marks: [] }, 0), scout)
    assert.equal(picked.text, '@' + scout.name + ' please')
    assert.equal(references(picked.marks)[0].length, scout.name.length + 1)
})

test('GTK selections keep the picker and the caret after emoji in the middle of a message', () => {
    const draft = type('🌻 Ask @', { text: ' now', marks: [] }, 0)
    const range = gtkSelection(draft.text, { start: 7, end: 7 })
    const open = moveCaret(draft, range.start, range.end)
    const items = choices(open, [report], [scout])
    assert.equal(choiceLabel(items, 0), 'Bot Café Scout 🌱, @trails, 1 of 2')
    assert.equal(choiceLabel(items, 1), 'Skill export-report, Exports the report., 2 of 2')
    const sent = choose(open, scout)
    const at = gtkCaret(sent.text, sent.caret)
    assert.equal([...sent.text].slice(at).join(''), sent.text.slice(sent.caret))
    assert.deepEqual(gtkSelection(sent.text, { start: 6, end: at }), { start: 7, end: sent.caret })
    assert.deepEqual(references(sent.marks), [{ kind: 'bot', id: scout.id, start: 7, length: scout.name.length + 1 }])
})
