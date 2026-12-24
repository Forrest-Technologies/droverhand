import test from 'node:test'
import assert from 'node:assert/strict'
import { createConversationFind } from '../src/conversationFind.ts'
import { findable, inWork, sameWords } from '../src/findText.ts'
import { builtinThemes } from '../src/palette.ts'
import { drawnBlocks } from '../src/replyBlocks.ts'
import { cut, findBudget, findIn, fold, needleOf } from '../src/textFinder.ts'
import { contrast } from '../src/themeColor.ts'
import { projectHistory, projectThread } from '../src/view.ts'
import { findConversation, findQueries } from './fixtures/findConversation.mjs'

const plain = { matchCase: false, wholeWord: false }
const message = (text, change = {}) => ({ id: 'sample', role: 'assistant', text, files: [], tools: [], ...change })
const starts = (text, query, options = plain) => findIn(text, needleOf(query, options), 0, text.length).starts

test('every part of a reply is the text its spans draw, in reading order', () => {
    const text = [
        '# A **bold** heading', 'Soft *italic* and `code` with [a link](https://example.test/a)\nand a second line.',
        '- first\n- **second**\n  - nested', '- [x] done\n- [ ] not done', '1. one\n2. two', '> quoted `words`',
        '```js\nconst sample = 1\n\nsample()\n```', '| Place | *Grade* |\n| --- | --- |\n| north | `easy` |', 'Last \\*plain\\* line.',
    ].join('\n\n')
    const blocks = drawnBlocks(text, undefined, true)
    const parts = findable(message(text))
    const drawn = blocks.flatMap((block, index) => block.rows?.length
        ? block.rows.flatMap((cells, row) => cells.map((cell, column) => ['block' + index + '/' + row + '/' + column, cell]))
        : [['block' + index, block.spans]])
        .map(([part, spans]) => ({ part, text: spans.map(span => span.text).join('') })).filter(({ text }) => text)
    assert.deepEqual(parts, drawn)
    const words = parts.map(part => part.text).join('\n')
    for (const shown of ['A bold heading', 'Soft italic and code with a link', 'nested', '(https://example.test/a)', 'quoted words',
        'sample()', 'easy', '*plain*'])
        assert.ok(words.includes(shown), shown)
    for (const hidden of ['**', '```', '---']) assert.ok(!words.includes(hidden), hidden)
})

test('files, tools, cards and handed-off work are searched where they are drawn', () => {
    const parts = findable(message('Here.', {
        files: [{ name: 'trail-map.pdf' }], tools: ['map_lookup'],
        cards: [{ toolCallId: 'a', title: 'Choose', text: 'Pick one', content: { kind: 'choices', options: ['North', 'South'] } }],
        handoffs: [{ task: 'Check it', outcome: 'done', answer: 'It is fine' }],
    }))
    assert.deepEqual(parts.slice(1), [
        { part: 'file0', text: 'trail-map.pdf' }, { part: 'tool0', text: 'map_lookup' },
        { part: 'card0/title', text: 'Choose' }, { part: 'card0/text', text: 'Pick one' },
        { part: 'card0/option/0', text: 'North' }, { part: 'card0/option/1', text: 'South' },
        { part: 'work0/task', text: 'Check it' }, { part: 'work0/answer', text: 'It is fine' },
    ])
    assert.ok(inWork('work0/task', 0))
    assert.ok(!inWork('work10/task', 1))
    assert.deepEqual(findable(message('**as typed**', { role: 'user' })), [{ part: 'text', text: '**as typed**' }])
})

test('source titles and the pages a bot looked up are searched, and addresses are not', () => {
    const page = title => ({ base: 'sample', page: title, title })
    const links = [{ title: 'Sample tide table', site: 'example.test', address: 'https://example.test/heron' },
        { title: 'https://example.test/bare', site: 'example.test', address: 'https://example.test/bare' }]
    const row = message('Here.', { links, lookups: [
        { toolCallId: 'a', kind: 'pages', query: 'shore', pages: [page('Egret nests'), page('Dunes')] },
        { toolCallId: 'b', kind: 'page', verb: 'Read', page: page('Harbor rules') },
    ] })
    assert.deepEqual(findable(row).slice(1), [
        { part: 'lookup0', text: 'Found 2 pages for "shore"' }, { part: 'lookup0/0', text: 'Egret nests' },
        { part: 'lookup0/1', text: 'Dunes' }, { part: 'lookup1', text: 'Read Harbor rules' },
        { part: 'link0', text: 'Sample tide table' },
    ])
    assert.ok(!sameWords(row, { ...row, links: [{ ...links[0], title: 'Tides' }] }))
    assert.ok(!sameWords(row, { ...row, lookups: [] }))
})

test('only a message that says something else counts as changed', () => {
    const one = message('Same', { cards: [{ title: 'A' }] })
    assert.ok(sameWords(one, { ...one, cards: [{ title: 'A' }], reactions: [{ key: 'good' }] }))
    assert.ok(!sameWords(one, { ...one, text: 'Other' }))
    assert.ok(!sameWords(one, { ...one, cards: [{ title: 'B' }] }))
    assert.ok(!sameWords(one, { ...one, tools: ['map_lookup'] }))
})

test('matching folds case and white space and never moves an offset', () => {
    assert.deepEqual(starts('Cat category cat', 'cat'), [0, 4, 13])
    assert.deepEqual(starts('Cat category cat', 'cat', { ...plain, matchCase: true }), [4, 13])
    assert.deepEqual(starts('Cat category cat', 'Cat', { ...plain, matchCase: true }), [0])
    assert.deepEqual(starts('Cat category cat', 'cat', { ...plain, wholeWord: true }), [0, 13])
    assert.deepEqual(starts('north\nridge, north\u00a0ridge', '  north   ridge '), [0, 13])
    assert.deepEqual(starts('aaaa', 'aa'), [0, 2])
    assert.deepEqual(starts('ΟΔΟΣ οδος', 'οδός'.normalize('NFD').replace(/\u0301/g, '')), [0, 5])
    for (const text of ['İstanbul trail', '𐐀 trail', 'ẞ trail 😀 trail']) {
        assert.equal(fold(text, false).length, text.length)
        for (const start of starts(text, 'TRAIL')) assert.equal(text.slice(start, start + 5), 'trail')
        assert.ok(starts(text, 'TRAIL').length)
    }
    assert.deepEqual(starts('snake_case case', 'case', { ...plain, wholeWord: true }), [11])
    assert.deepEqual(starts('a.*b a.*b', '.*'), [1, 6])
    assert.equal(needleOf('  \n ', plain), undefined)
})

test('a match across two stretches is found once', () => {
    const text = 'x'.repeat(17) + 'alpha' + 'y'.repeat(20) + 'alpha'
    const needle = needleOf('alpha', plain)
    for (const room of [1, 3, 5, 19, 20, 100]) {
        const found = []
        for (let from = 0; from < text.length;) {
            const step = findIn(text, needle, from, room)
            assert.ok(step.examined <= room + needle.words.length)
            found.push(...step.starts)
            from = step.next
        }
        assert.deepEqual(found, [17, 42], 'room ' + room)
    }
})

test('drawn text is cut at its matches, across the spans of one part', () => {
    const ranges = [{ start: 2, length: 4, current: false }, { start: 8, length: 2, current: true }]
    assert.deepEqual(cut('one two', 0, ranges), [
        { text: 'on' }, { text: 'e tw', match: 'one' }, { text: 'o' },
    ])
    assert.deepEqual(cut('one t', 0, ranges).at(-1), { text: 'e t', match: 'one' })
    assert.deepEqual(cut('wo end', 5, ranges), [
        { text: 'w', match: 'one' }, { text: 'o ' }, { text: 'en', match: 'current' }, { text: 'd' },
    ])
    assert.deepEqual(cut('far away', 40, ranges), [{ text: 'far away' }])
})

test('reference fixture queries stay within the work budget', () => {
    const { thread, user, rows } = findConversation()
    assert.match(thread.title, /Sample data/)
    const { messages } = projectHistory(projectThread(thread), { messages: rows, hasEarlier: false }, user)
    const shown = messages.filter(row => row.role !== 'tool')
    const total = shown.flatMap(findable).reduce((sum, segment) => sum + segment.text.length, 0)
    const replies = shown.filter(row => row.role === 'assistant' && row.text)
    assert.equal(shown.length, 2000)
    assert.ok(replies.every(row => row.text.length >= 400 && row.text.length <= 2000))
    assert.equal(shown.flatMap(row => row.tools).length, 200)
    assert.equal(shown.flatMap(row => row.handoffs ?? []).length, 20)
    assert.equal(replies.filter(row => row.text.includes('```')).length, 100)
    assert.equal(replies.filter(row => row.text.includes('| ---')).length, 20)
    const queued = []
    let clock = 0
    const find = createConversationFind({
        changed: () => {}, bot: () => 'Sample scout',
        later: run => {
            queued.push(run)
            return () => queued.splice(queued.indexOf(run), 1)
        },
        // The clock always says the frame is over, so each run is one slice.
        now: () => clock += 100,
    })
    find.update(shown, false)
    find.show()
    for (const query of findQueries) {
        const before = find.examined
        let last = before
        let slices = 0
        find.type(query.text)
        while (queued.length) {
            queued.shift()()
            assert.ok(find.examined - last <= findBudget + query.text.length, query.name)
            last = find.examined
            slices++
        }
        const examined = find.examined - before
        assert.equal(find.view.matches.length, query.matches, query.name)
        assert.equal(find.view.status, '1 of ' + query.matches)
        assert.ok(examined >= total && examined <= 2 * total, query.name)
        assert.ok(slices > total / findBudget)
    }
    const lantern = shown.filter(row => findable(row).some(part => part.text.includes('lantern')))
    assert.ok(lantern.every(row => !row.text && row.tools.length > 1))
})

test('search highlight pairs clear contrast in every built-in theme, dark, light and black', () => {
    for (const theme of builtinThemes()) for (const { light, dark, black } of theme.variants) {
        for (const colors of [light, dark, black]) {
            const pairs = [[colors.intent, colors.over], [colors.on, colors.intent], [colors.sub, colors.base]]
            for (const [ink, surface] of pairs) assert.ok(contrast(ink, surface) >= 4.5, theme.id + ' ' + ink + ' on ' + surface)
        }
    }
})
