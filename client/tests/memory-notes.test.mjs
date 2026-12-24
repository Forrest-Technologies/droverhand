import assert from 'node:assert/strict'
import test from 'node:test'
import {
    countLine,
    filterNotes,
    fitSentence,
    notesFile,
    notesFileName,
    searchShows,
    takesNotes,
    withheldSentence,
} from '../src/memoryNotes.ts'

const changedAt = '2026-12-18T12:00:00.123456Z'
function note(id, text, more = {}) {
    return { id: String(id), text, writtenBy: 'bot', changedAt, ...more }
}
function notes(count) {
    return Array.from({ length: count }, (_, at) => note(at, 'Sample note number ' + at))
}
function memory(list, more = {}) {
    return { enabled: true, nearlyFull: false, notes: list, ...more }
}
const tool = (name, grant, ceiling = 'allow') => ({ name, grant, ceiling })

test('What does not fit is said only when something is left out', () => {
    const nineteen = notes(19).map((item, at) => ({ ...item, given: at < 14 }))
    assert.equal(fitSentence('Atlas', memory(nineteen), true),
        'Atlas is given 14 of 19 notes on each run. The 5 oldest do not fit.')
    const one = notes(3).map((item, at) => ({ ...item, given: at < 2 }))
    assert.equal(fitSentence('Atlas', memory(one), true),
        'Atlas is given 2 of 3 notes on each run. The oldest does not fit.')
    assert.equal(fitSentence('Atlas', memory(notes(3).map(item => ({ ...item, given: true }))), true), '')
    assert.equal(fitSentence('Atlas', memory(notes(3)), true), '', 'an answer without marks claims nothing')
})

test('A bot with every memory tool off is never said to be given its notes', () => {
    const off = ['memory.save', 'memory.change', 'memory.forget', 'memory.list'].map(name => tool(name, 'off'))
    assert.equal(takesNotes(off), false)
    assert.equal(takesNotes([...off, tool('memory.search', 'allow')]), false, 'searching alone gives no notes')
    assert.equal(takesNotes([...off.slice(1), tool('memory.save', 'ask')]), true)
    assert.equal(takesNotes([...off.slice(1), tool('memory.save', 'allow', 'off')]), false, 'a parent holds it off')
    const left = memory(notes(4).map((item, at) => ({ ...item, given: at < 2 })))
    assert.equal(fitSentence('Atlas', left, false), '')
    assert.equal(withheldSentence('Atlas', left, false), 'Every memory tool is off for Atlas, so it is given no notes.')
    // A member may not read the tools, so the sentence speaks of size and not of what the bot is given.
    assert.equal(fitSentence('Atlas', left), '2 of 4 notes fit in what Atlas can be given on a run. The 2 oldest do not fit.')
    assert.equal(withheldSentence('Atlas', left), '')
})

test('A bot with memory off is said to be given no notes', () => {
    const off = memory(notes(4).map(item => ({ ...item, given: false })), { enabled: false })
    assert.equal(fitSentence('Atlas', off, true), '')
    assert.equal(withheldSentence('Atlas', off, true), 'Memory is off for Atlas, so it is not given these.')
    assert.equal(withheldSentence('Atlas', undefined, true), '')
})

test('Search shows above twelve notes only', () => {
    assert.equal(searchShows(notes(12)), false)
    assert.equal(searchShows(notes(13)), true)
})

test('Filters notes by all words in any order, ignoring case', () => {
    const list = [note(1, 'Prefers GREEN tea in the morning'), note(2, 'Tea at four'), note(3, 'Lives in Lisbon')]
    assert.deepEqual(filterNotes(list, 'tea green').map(item => item.id), ['1'])
    assert.deepEqual(filterNotes(list, '  TEA ').map(item => item.id), ['1', '2'])
    assert.deepEqual(filterNotes(list, '   '), list)
    assert.deepEqual(filterNotes(list, 'coffee'), [])
})

test('The count line follows the filter', () => {
    const list = notes(41)
    assert.equal(countLine(filterNotes(list, 'number 4').length, list.length), '5 of 41 notes')
    assert.equal(countLine(filterNotes(list, 'number 40').length, list.length), '1 of 41 notes')
})

test('A note edited while filtered stays until the search changes', () => {
    const list = [note(1, 'Now about something else'), note(2, 'Tea at four'), note(3, 'Lives in Lisbon')]
    assert.deepEqual(filterNotes(list, 'tea', new Set(['1'])).map(item => item.id), ['1', '2'])
    assert.deepEqual(filterNotes(list, 'tea at').map(item => item.id), ['2'])
})

test('A note added while filtered shows at the top', () => {
    const list = [note('new', 'Unrelated'), ...notes(13), note('tea', 'Tea at four')]
    const shown = filterNotes(list, 'tea', new Set(['new']))
    assert.deepEqual(shown.map(item => item.id), ['new', 'tea'])
    assert.equal(countLine(shown.length, list.length), '2 of 15 notes')
})

const now = new Date(2026, 11, 3, 9, 5)
const name = '../Atlas\\ *two*\n# [x](https://sample.test)'

test('Holds every note, whatever the filter', () => {
    const list = [note(1, 'Prefers tea'), note(2, 'Lives in Lisbon', { writtenBy: 'person' })]
    const day = new Date(changedAt).toLocaleDateString()
    assert.equal(notesFile({ bot: 'Atlas', person: 'Sam Sample', notes: list, now }), [
        '# What Atlas remembers about Sam Sample',
        '',
        `Saved ${now.toLocaleString()}. 2 notes.`,
        '',
        '- Prefers tea',
        `  Written by Atlas, ${day}`,
        '',
        '- Lives in Lisbon',
        `  Written by you, ${day}`,
        '',
    ].join('\n'))
    assert.match(notesFile({ bot: 'Atlas', person: 'Sam', notes: [list[0]], now }), /\. 1 note\.\n/)
})

test('The name uses only the handle’s letters and digits', () => {
    assert.equal(notesFileName('@at/las-..\\2', now), 'atlas2-notes-2026-12-03.md')
    assert.equal(notesFileName('../', now), 'bot-notes-2026-12-03.md')
})

test('A note that begins with Markdown stays a list item', () => {
    const list = [
        note(1, '# Not a heading\n\n- not a second item\n1. not a list\n> no quote\n    no code\n---\n===\n| a |'),
        note(2, '[open this](https://sample.test/a) or www.sample.test, <b>bold</b>, a@sample.test ![x](y)'),
        note(3, 'one\u2028# two\r\n## three\rfour'),
    ]
    const file = notesFile({ bot: name, person: 'Sam\n# Sample', notes: list, now })
    const lines = file.split('\n')
    assert.equal(lines.filter(line => line.startsWith('#')).length, 1, 'the only heading is the file’s own')
    assert.equal(lines.filter(line => line.startsWith('- ')).length, 3, 'one list item for each note')
    for (const line of lines.slice(4).filter(Boolean)) assert.match(line, /^(- |  )\S/)
    assert.doesNotMatch(file, /^\s*(#{1,6}\s+(?!What)|\d+\.\s|>|---|===|\|)/m)
    assert.doesNotMatch(file, /(^|[^\\])\]\(/, 'no link the bot chose')
    assert.doesNotMatch(file, /https?:\/\/|www\.|[^\\]<b>|a@/)
    assert.match(file, /^- \\# Not a heading\n {2}\\- not a second item\n {2}1\\\. not a list\n/m)
    assert.match(lines[0], /^# What \.\.\/Atlas\\\\ \\\*two\\\* # \\\[x\\\]\(https:\\\/\\\/sample\.test\) remembers about Sam # Sample$/)
})
