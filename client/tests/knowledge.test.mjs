import assert from 'node:assert/strict'
import test from 'node:test'
import {
    archiveName, baseChoices, baseName, changedBy, changedSince, comparedPages, historyRows, importCounts,
    importedSentence, keptFolders, linkTo, markedWords, openFolders, pageBody, pageTarget, refusedField, treeRows, treeStep,
} from '../src/knowledge.ts'
import { drawingOf, dotName, fit, linkedPages, nearPages, places, roomForTitles, zoomed } from '../src/knowledgeGraph.ts'
import { pagesOfFolder } from '../src/knowledgeFiles.ts'

const page = (id, path, title = path.split('/').at(-1), more = {}) =>
    ({ id, path, title, tainted: false, updatedAt: '2026-12-20T10:00:00Z', ...more })
const base = (id, more) => ({ id, name: null, botId: null, bots: [], pages: 1, unchecked: 0, updatedAt: '', ...more })
const drawn = rows => rows.map(row => '  '.repeat(row.level - 1) + (row.kind === 'folder' ? row.name + '/' : row.page.title))
const bots = [{ id: 'scout', name: 'Scout' }, { id: 'abe', name: 'Abe' }]

test('Shared bases come first, then the bots, then the pages of a removed bot', () => {
    const choices = baseChoices([
        base('own', { botId: 'scout' }), base('left', { botId: 'gone' }),
        base('z', { name: 'Zebra' }), base('a', { name: 'handbook' }),
    ], bots)
    assert.deepEqual(choices.map(row => row.name), ['handbook', 'Zebra', 'Abe', 'Scout', 'Pages of a removed bot'])
    // A bot that has written nothing is offered under its own id, without a base.
    assert.deepEqual([choices[2].id, choices[2].base, choices[3].id], ['abe', undefined, 'own'])
    assert.equal(baseName(base('own', { botId: 'scout' }), bots), 'Scout')
})

test('The tree puts the index first, then folders, then pages, and tells equal titles apart', () => {
    const pages = [
        page('1', 'notes', 'Notes'), page('2', 'index', 'Start'), page('3', 'people/zed', 'Zed'),
        page('4', 'people/family/ada', 'Ada'), page('5', 'draft', 'Notes'), page('6', 'people/index', 'All people'),
    ]
    const rows = treeRows(pages)
    assert.deepEqual(drawn(rows), ['Start', 'people/', '  family/', '    Ada', '  All people', '  Zed', 'Notes', 'Notes'])
    assert.deepEqual(rows.filter(row => row.showPath).map(row => row.page.path), ['draft', 'notes'])
    assert.equal(rows[1].pages, 3)
    assert.deepEqual(drawn(treeRows(pages, new Set(['people']))),
        ['Start', 'people/', '  family/', '  All people', '  Zed', 'Notes', 'Notes'])
})

test('Open folders are kept by a page and a depth, never by their names', () => {
    const pages = [page('1', 'people/family/ada'), page('2', 'work/plan')]
    const kept = keptFolders(new Set(['people', 'people/family', 'gone']), pages)
    assert.deepEqual(kept, [['1', 1], ['1', 2]])
    assert.ok(!JSON.stringify(kept).includes('people'))
    assert.deepEqual([...openFolders(kept, pages)], ['people', 'people/family'])
    // The page moved, so its folder is found where the page is now.
    assert.deepEqual([...openFolders(kept, [page('1', 'friends/ada')])], ['friends'])
    assert.deepEqual([...openFolders(kept, [])], [])
})

test('Every key of the tree does what a tree does', () => {
    const rows = treeRows([page('1', 'people/ada', 'Ada'), page('2', 'work/plan', 'Plan'), page('3', 'about', 'About')], new Set(['people']))
    assert.deepEqual(drawn(rows), ['people/', '  Ada', 'work/', 'About'])
    const press = (at, key) => treeStep(rows, at, key)
    assert.deepEqual([press(0, 'ArrowDown'), press(3, 'ArrowDown'), press(0, 'ArrowUp')], [{ to: 1 }, { to: 3 }, { to: 0 }])
    assert.deepEqual([press(2, 'Home'), press(0, 'End')], [{ to: 0 }, { to: 3 }])
    assert.deepEqual([press(0, 'ArrowRight'), press(2, 'ArrowRight'), press(1, 'ArrowRight')], [{ to: 1 }, { open: 'work' }, undefined])
    assert.deepEqual([press(0, 'ArrowLeft'), press(1, 'ArrowLeft'), press(3, 'ArrowLeft')], [{ close: 'people' }, { to: 0 }, undefined])
    assert.deepEqual([press(1, 'Enter'), press(0, 'Enter'), press(2, ' ')], [{ choose: '1' }, { close: 'people' }, { open: 'work' }])
    // A letter goes to the next row that starts with it, and round again from the end.
    assert.deepEqual([press(0, 'a'), press(1, 'A'), press(3, 'a'), press(0, 'x')], [{ to: 1 }, { to: 3 }, { to: 1 }, undefined])
    assert.deepEqual([press(0, 'Tab'), press(9, 'End')], [undefined, undefined])
})

test('Only a link to a Markdown file inside the base names a page', () => {
    for (const [href, path] of [
        ['people/ada.md', 'people/ada'], ['people/ada%20b.md#work', 'people/ada b'], ['INDEX.MD', 'INDEX'],
        ['https://example.com/a.md', undefined], ['javascript:a.md', undefined], ['/chats/a.md', undefined],
        ['people/ada', undefined], ['%E0%A4%A.md', undefined], ['#work', undefined],
    ]) assert.equal(pageTarget(href), path, href)
    assert.equal(linkTo(page('1', 'work/plan', 'Plan [v2] `x`')), '[Plan \\[v2\\] \\`x\\`](work/plan.md)')
})

test('A first heading that only repeats the title is not drawn twice', () => {
    assert.equal(pageBody({ title: 'Plan', text: '# Plan\n\nFirst.' }), 'First.')
    assert.equal(pageBody({ title: 'Plan', text: '# Plan #\nFirst.' }), 'First.')
    for (const text of ['# Plans\n\nFirst.', '## Plan\n\nFirst.', 'First.\n\n# Plan'])
        assert.equal(pageBody({ title: 'Plan', text }), text)
})

test('A refused save is shown at the field it is about', () => {
    assert.equal(refusedField('There is already a page at that path. Change that one, or choose another path.'), 'path')
    assert.equal(refusedField('Give the page a title of 1 to 200 characters.'), 'title')
    assert.equal(refusedField('A page holds 20,000 characters, and this one has 20,001. Split it into two linked pages.'), 'text')
    assert.equal(refusedField('This space holds 500 pages, and that is the most it can hold.'), undefined)
})

const line = (number, more) => ({
    id: 'c' + number, number, pageId: 'p' + number, operationId: 'o' + number, kind: 'changed', path: 'a', title: 'Plan',
    userId: null, botId: null, threadId: null, at: '2026-12-20T10:00:00Z', mine: false, ...more,
})

test('History names who made a change and joins the lines of one operation', () => {
    assert.equal(changedBy(line(1, { botId: 'scout' }), bots), 'Scout')
    assert.equal(changedBy(line(1, { botId: 'gone' }), bots), 'A removed bot')
    assert.equal(changedBy(line(1, { userId: 'u', mine: true }), bots), 'You')
    assert.equal(changedBy(line(1, { userId: 'u' }), bots), 'Another person')
    assert.equal(changedBy(line(1), bots), 'Someone who is no longer here')
    const changes = [
        line(5, { botId: 'scout', kind: 'relinked', operationId: 'merge', title: 'Start' }),
        line(4, { botId: 'scout', kind: 'relinked', operationId: 'merge', title: 'Work' }),
        line(3, { botId: 'scout', kind: 'merged', operationId: 'merge', title: 'Draft' }),
        line(2, { mine: true, userId: 'u', kind: 'undone', title: 'Plan' }),
        line(1, { botId: 'scout', kind: 'created', title: 'Plan' }),
    ]
    assert.deepEqual(historyRows(changes, bots).map(row => row.sentence), [
        'Scout merged Draft into another page and changed 2 more pages', 'You undid a change to Plan', 'Scout created Plan',
    ])
})

test('An undo says when another page of the change was changed again', () => {
    const changes = [
        line(4, { pageId: 'start' }),
        line(3, { pageId: 'start', operationId: 'merge', kind: 'relinked' }),
        line(2, { pageId: 'draft', operationId: 'merge', kind: 'merged' }),
    ]
    const rows = historyRows(changes, bots)
    assert.equal(changedSince(rows[1], changes), true)
    assert.equal(changedSince(rows[1], changes.slice(1)), false)
    assert.equal(changedSince(rows[0], changes), false)
})

const version = (text, more = {}) => ({ path: 'plan', title: 'Plan', text, tainted: false, ...more })

test('A change is shown as the lines before and after it', () => {
    assert.deepEqual(comparedPages(version('one\ntwo\nthree\nfour'), version('one\n2\nthree\nfour\nfive')), [
        { kind: 'same', text: 'Plan\nplan\n\none' },
        { kind: 'before', text: 'two' },
        { kind: 'after', text: '2' },
        { kind: 'same', text: 'three\nfour' },
        { kind: 'after', text: 'five' },
    ])
    assert.deepEqual(comparedPages(version('a'), version('a', { title: 'Plans' })), [
        { kind: 'before', text: 'Plan' }, { kind: 'after', text: 'Plans' }, { kind: 'same', text: 'plan\n\na' },
    ])
    assert.deepEqual(comparedPages(version('a'), version('a')), [{ kind: 'same', text: 'Plan\nplan\n\na' }])
    // Two long texts with nothing in common are one change, and quickly.
    const long = word => Array.from({ length: 3000 }, (_, at) => word + at).join('\n')
    assert.deepEqual(comparedPages(version(long('a')), version(long('b'))).map(part => part.kind), ['same', 'before', 'after'])
})

test('Found words are marked by their place, and a place outside the text is left out', () => {
    assert.deepEqual(markedWords({ snippet: 'the plan of plans', matches: [{ start: 12, length: 5 }, { start: 4, length: 4 }] }), [
        { text: 'the ', found: false }, { text: 'plan', found: true }, { text: ' of ', found: false }, { text: 'plans', found: true },
    ])
    assert.deepEqual(markedWords({ snippet: 'plan', matches: [{ start: 2, length: 9 }] }), [{ text: 'plan', found: false }])
})

test('An import counts only what will be kept', () => {
    const row = (change, problem = null) => ({ path: 'a', title: 'A', text: '', cut: false, change, problem })
    const review = pages => ({ reviewed: 'r', pages, otherFiles: 0, problem: null })
    const mixed = review([row('new'), row('new', 'This path cannot be used.'), row('replaces'), row('same')])
    assert.deepEqual(importCounts(mixed, false), { replaces: 1, kept: 1, nothing: false })
    assert.deepEqual(importCounts(mixed, true), { replaces: 1, kept: 2, nothing: false })
    assert.deepEqual(importCounts(review([row('same')]), true), { replaces: 0, kept: 0, nothing: true })
    assert.equal(importCounts(review([]), true).nothing, false)
    assert.equal(importedSentence({ created: 1, replaced: 0 }), 'Imported 1 page. It is marked as not checked.')
    assert.equal(importedSentence({ created: 2, replaced: 1 }), 'Imported 3 pages. They are marked as not checked.')
})

test('The archive is named after the base, without what a file name cannot hold', () => {
    assert.equal(archiveName('Team handbook'), 'Team handbook.zip')
    assert.equal(archiveName('../a:b\\c\n'), 'a b c.zip')
    assert.equal(archiveName('...'), 'knowledge.zip')
})

test('A chosen folder gives its Markdown files, without its own name', async () => {
    const text = words => async () => new TextEncoder().encode(words)
    const read = []
    const files = [
        { path: 'vault/index.md', read: text('# Start') },
        { path: 'vault/people/Ada.MD', read: text('Ada') },
        { path: 'vault/photo.png', read: async () => { read.push('photo'); return new Uint8Array() } },
        { path: 'vault/.trash/old.md', read: async () => { read.push('trash'); return new Uint8Array() } },
        { path: 'vault/broken.md', read: async () => new Uint8Array([0xff, 0xfe, 0x00]) },
    ]
    assert.deepEqual(await pagesOfFolder(files), {
        files: [{ path: 'index.md', text: '# Start' }, { path: 'people/Ada.MD', text: 'Ada' }], others: 3,
    })
    assert.deepEqual(read, [])
})

const graph = {
    pages: [page('1', 'index', 'Start'), page('2', 'work/plan', 'Plan'), page('3', 'work/budget', 'Budget'), page('4', 'alone', 'Alone')],
    links: [
        { from: '1', to: '2', path: 'work/plan' }, { from: '2', to: '3', path: 'work/budget' },
        { from: '3', to: null, path: 'work/2027' }, { from: '2', to: null, path: 'work/2027' },
    ],
}

test('The drawing has every page once, and one dot for a path with no page', () => {
    const drawing = drawingOf(graph)
    assert.deepEqual(drawing.dots.map(dot => dot.title), ['Start', 'Budget', 'Plan', 'Alone', 'work/2027'])
    assert.equal(drawing.lines.length, 4)
    const name = title => dotName(drawing.dots.find(dot => dot.title === title), drawing.lines)
    assert.equal(name('Plan'), 'Plan, links to 2 pages, linked from 1 page')
    assert.equal(name('work/2027'), 'work/2027, no page yet')
    // A link whose page is not in the answer has no line without an end.
    assert.deepEqual(drawingOf({ pages: graph.pages.slice(0, 1), links: graph.links }).lines, [])
})

test('A large base is drawn around one page, up to two links away', () => {
    assert.deepEqual(nearPages(graph, '1').pages.map(row => row.title), ['Start', 'Plan', 'Budget'])
    assert.deepEqual(nearPages(graph, '1', 1).pages.map(row => row.title), ['Start', 'Plan'])
    assert.deepEqual(nearPages(graph, '4').pages.map(row => row.title), ['Alone'])
})

test('The list of links says the same as the drawing', () => {
    assert.deepEqual(linkedPages(graph).map(row => [row.page.title, row.to.map(link => link.path), row.from.map(from => from.title)]), [
        ['Start', ['work/plan'], []], ['Budget', ['work/2027'], ['Plan']],
        ['Plan', ['work/budget', 'work/2027'], ['Start']], ['Alone', [], []],
    ])
})

test('The same base always gives the same drawing, and no two pages share a place', () => {
    const drawing = drawingOf(graph)
    const first = places(drawing), second = places(drawingOf(graph))
    assert.deepEqual([...first], [...second])
    const all = [...first.values()]
    for (const [at, one] of all.entries()) for (const other of all.slice(at + 1))
        assert.ok(Math.hypot(one.x - other.x, one.y - other.y) > 0.3)
    // Linked pages stand closer together than pages that have nothing to do with each other.
    const far = (a, b) => Math.hypot(first.get(a).x - first.get(b).x, first.get(a).y - first.get(b).y)
    assert.ok(far('1', '2') < far('1', '3'))
})

test('A drawing of the most pages at once is placed without holding up the screen', () => {
    const pages = Array.from({ length: 300 }, (_, at) => page(String(at), 'p' + at))
    const links = pages.slice(1).map((row, at) => ({ from: row.id, to: String(Math.floor(at / 3)), path: 'p' }))
    const began = performance.now()
    const found = places(drawingOf({ pages, links }))
    assert.equal(found.size, 300)
    assert.ok([...found.values()].every(place => Number.isFinite(place.x) && Number.isFinite(place.y)))
    assert.ok(performance.now() - began < 5000)
})

test('Fit shows every dot, and a change of size keeps the point under the fingers', () => {
    const all = [{ x: -10, y: 0 }, { x: 10, y: 5 }]
    const view = fit(all, 400, 300, 40, 90)
    for (const place of all) {
        const x = view.x + place.x * view.scale, y = view.y + place.y * view.scale
        assert.ok(x >= 39.9 && x <= 360.1 && y >= 39.9 && y <= 260.1)
    }
    assert.equal(fit([{ x: 1, y: 1 }], 400, 300, 40, 90).scale, 90)
    const at = { x: 100, y: 50 }, near = zoomed(view, 2, at, 1, 1000)
    const point = seen => [(at.x - seen.x) / seen.scale, (at.y - seen.y) / seen.scale]
    assert.deepEqual(point(near).map(value => value.toFixed(6)), point(view).map(value => value.toFixed(6)))
    assert.equal(zoomed(view, 1000, at, 1, 50).scale, 50)
})

test('Titles never cover each other, except the ones a person asked for', () => {
    const labels = [{ key: 'a', x: 0, y: 0, width: 100 }, { key: 'b', x: 40, y: 5, width: 100 }, { key: 'c', x: 300, y: 0, width: 80 }]
    assert.deepEqual([...roomForTitles(labels, 20, new Set())], ['a', 'c'])
    assert.deepEqual([...roomForTitles(labels, 20, new Set(['b']))].sort(), ['b', 'c'])
})
