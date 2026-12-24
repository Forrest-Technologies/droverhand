import test from 'node:test'
import assert from 'node:assert/strict'
import { createConversationFind, findDelay } from '../src/conversationFind.ts'

const row = (id, text, change = {}) => ({ id, role: 'assistant', text, files: [], tools: [], owned: true, ...change })
const mine = (id, text, change = {}) => row(id, text, { role: 'user', ...change })

function open(rows, { budget, incomplete = false, slow = false } = {}) {
    const queued = []
    const views = []
    let clock = 0
    const find = createConversationFind({
        changed: view => views.push(view), bot: () => 'Atlas', budget,
        later: (run, delay) => {
            const item = { run, delay }
            queued.push(item)
            return () => {
                const at = queued.indexOf(item)
                if (at >= 0) queued.splice(at, 1)
            }
        },
        now: () => slow ? clock += 100 : clock,
    })
    const tick = () => queued.shift()?.run()
    const settle = () => {
        while (queued.length) tick()
    }
    find.update(rows, incomplete)
    find.show()
    return { find, queued, views, tick, settle, search: text => {
        find.type(text)
        settle()
    } }
}
const at = ({ matches, index }) => matches[index]
const spoken = find => find.view.spoken?.words

test('search counts, steps and wraps at both ends', () => {
    const { find, search } = open([mine('a', 'Alpha first'), row('b', 'One alpha and another alpha')])
    search('alpha')
    assert.equal(find.view.status, '1 of 3')
    assert.equal(find.view.index, 0)
    assert.equal(spoken(find), '3 matches')
    assert.equal(find.view.landing, 1)
    find.next()
    assert.equal(find.view.status, '2 of 3')
    assert.equal(spoken(find), 'Match 2 of 3, in Atlas’s reply, One alpha and another alpha')
    find.next()
    assert.equal(find.view.status, '3 of 3')
    find.next()
    assert.equal(find.view.status, '1 of 3')
    assert.equal(spoken(find), 'Back at the first match. Match 1 of 3, in your message, Alpha first')
    find.previous()
    assert.equal(find.view.status, '3 of 3')
    assert.ok(spoken(find).startsWith('At the last match. Match 3 of 3'))
    assert.equal(find.view.landing, 5)
})

test('a streaming reply keeps the current match and reads only itself again', () => {
    const first = row('a', 'alpha alpha')
    const live = row('b', 'Now')
    const { find, search, views } = open([first, live])
    search('alpha')
    const before = at(find.view)
    const said = find.view.spoken
    const { landing } = find.view
    const { examined } = find
    const seen = views.length
    find.update([first, { ...live, text: 'Now writing' }], false)
    assert.equal(views.length, seen, 'text without a match draws nothing again')
    find.update([{ ...first }, { ...live, text: 'Now writing alpha' }], false)
    assert.equal(find.view.matches.length, 3)
    assert.equal(at(find.view), before)
    assert.equal(find.view.status, '1 of 3')
    assert.equal(find.view.spoken, said)
    assert.equal(find.view.landing, landing)
    assert.equal(find.examined - examined, 'Now writing'.length + 'Now writing alpha'.length)
})

test('an edit that removes the current match moves to the next one without a jump', () => {
    const rows = [mine('a', 'alpha'), row('b', 'then alpha'), row('c', 'alpha')]
    const { find, search } = open(rows)
    search('alpha')
    const { landing } = find.view
    find.update([mine('a', 'beta'), rows[1], rows[2]], false)
    assert.equal(at(find.view).message, 'b')
    assert.equal(find.view.status, '1 of 2')
    assert.equal(spoken(find), 'Match 1 of 2, in Atlas’s reply, then alpha')
    assert.equal(find.view.landing, landing)
    find.next()
    find.update([mine('a', 'beta'), rows[1]], false)
    assert.equal(at(find.view).message, 'b', 'past the last one it starts again')
    find.update([mine('a', 'beta')], false)
    assert.equal(find.view.index, -1)
    assert.equal(find.view.status, 'No matches')
    assert.equal(spoken(find), 'No matches for alpha')
})

test('a deleted message hands the current match to the one after it', () => {
    const rows = ['a', 'b', 'c'].map(id => row(id, 'alpha ' + id))
    const { find, search } = open(rows)
    search('alpha')
    find.next()
    find.update([rows[0], rows[2]], false)
    assert.equal(at(find.view).message, 'c')
    assert.equal(find.view.status, '2 of 2')
})

test('a version switch searches only the version shown', () => {
    const { find, search } = open([row('one', 'alpha in the first version')])
    search('alpha')
    assert.equal(find.view.matches.length, 1)
    find.update([row('two', 'the other version')], false)
    assert.equal(find.view.matches.length, 0)
    find.update([row('two', 'alpha, alpha')], false)
    assert.deepEqual(find.view.matches.map(match => match.message), ['two', 'two'])
})

test('sliced counting reports progress until it settles', () => {
    const { find, tick, settle } = open([mine('a', 'alpha '.repeat(33) + 'xx')], { budget: 20, slow: true })
    find.type('alpha')
    tick()
    tick()
    assert.equal(find.view.counting, true)
    assert.match(find.view.status, /^Counting, \d+ so far$/)
    assert.equal(find.view.spoken, undefined)
    settle()
    assert.equal(find.view.counting, false)
    assert.equal(find.view.status, '1 of 33')
})

test('match case and whole words search again at once', () => {
    const { find, search, queued } = open([mine('a', 'Cat category cat')])
    search('Cat')
    assert.equal(find.view.matches.length, 3)
    find.toggle('matchCase')
    assert.equal(find.view.matches.length, 1)
    find.toggle('matchCase')
    find.toggle('wholeWord')
    assert.equal(find.view.matches.length, 2)
    assert.equal(queued.length, 0)
})

test('spoken words name the speaker and at most twelve words, and never follow key presses', () => {
    const long = Array.from({ length: 30 }, (_, index) => 'w' + index).join(' ')
    const { find, search, queued, views } = open([
        mine('a', long + ' alpha ' + long), mine('b', 'alpha', { owned: false }), row('c', long + ' alpha.'),
    ])
    find.type('a')
    find.type('al')
    find.type('alp')
    assert.deepEqual(queued.map(item => item.delay), [findDelay])
    assert.ok(views.every(view => !view.spoken))
    search('alpha')
    assert.equal(spoken(find), '3 matches')
    find.previous()
    const words = spoken(find).split('in Atlas’s reply, ')[1].split(' ')
    assert.equal(words.length, 12)
    assert.equal(words.at(-1), 'alpha.')
    find.next()
    const [, own] = spoken(find).split('in your message, ')
    assert.equal(own.split(' ').length, 12)
    assert.ok(own.includes(' alpha '))
    find.next()
    assert.ok(spoken(find).endsWith('in a member’s message, alpha'))
    search('nothing here')
    assert.equal(spoken(find), 'No matches for nothing here')
})

test('close keeps the words and reset forgets everything', () => {
    const { find, search } = open([mine('a', 'alpha')])
    search('alpha')
    assert.ok(find.marksFor('a'))
    find.close()
    assert.equal(find.view.open, false)
    assert.deepEqual(find.view.matches, [])
    assert.equal(find.view.query, 'alpha')
    assert.equal(find.marksFor('a'), undefined)
    const { examined } = find
    find.update([mine('a', 'alpha alpha')], false)
    assert.equal(find.examined, examined, 'a closed bar reads nothing')
    find.show()
    assert.equal(find.view.status, '1 of 2')
    find.reset()
    assert.equal(find.view.query, '')
    assert.equal(find.view.open, false)
})

test('an empty field clears at once and a pending search can be stepped into', () => {
    const { find, search, queued } = open([mine('a', 'alpha alpha')])
    search('alpha')
    find.type('')
    assert.equal(find.view.status, '')
    assert.deepEqual(find.view.matches, [])
    find.type('alpha')
    find.next()
    assert.equal(queued.length, 0)
    assert.equal(find.view.status, '1 of 2')
    find.type('beta')
    find.close()
    assert.equal(queued.length, 0, 'closing drops the pending search')
})

test('a search result opens find on its words at its message', () => {
    const { find } = open([row('a', 'alpha'), row('b', 'one'), row('c', 'alpha alpha')])
    find.show({ text: 'alpha', message: 'c' })
    assert.equal(find.view.query, 'alpha')
    assert.equal(find.view.status, '2 of 3')
    assert.equal(at(find.view).message, 'c')
    find.show({ text: 'alpha', message: 'b' })
    assert.equal(find.view.status, '3 matches')
    assert.equal(find.view.index, -1)
    find.next()
    assert.equal(at(find.view).message, 'c')
    find.show({ text: 'alpha', message: 'b' })
    find.previous()
    assert.equal(at(find.view).message, 'a')
})

test('the count says when other messages are still on the server', () => {
    const newest = row('b', 'alpha')
    const { find, search } = open([newest], { incomplete: true })
    search('alpha')
    assert.equal(find.view.status, '1 of 1 in loaded messages')
    assert.equal(spoken(find), '1 match in loaded messages')
    const { landing } = find.view
    find.more()
    find.update([row('a', 'alpha alpha'), newest], false)
    assert.equal(find.view.status, '3 of 3')
    assert.equal(spoken(find), '3 matches')
    assert.equal(at(find.view).message, 'b')
    assert.equal(find.view.landing, landing + 1, 'rows went in above, so the match is shown again')
    search('beta')
    assert.equal(find.view.status, 'No matches')
})

test('one message’s marks stay the same object until they change', () => {
    const { find, search } = open([row('a', 'alpha **alpha**\n\nalpha'), row('b', 'alpha')])
    search('alpha')
    const other = find.marksFor('b')
    const first = find.marksFor('a')
    assert.deepEqual([...first.parts], [
        ['block0', [{ start: 0, length: 5, current: true }, { start: 6, length: 5, current: false }]],
        ['block1', [{ start: 0, length: 5, current: false }]],
    ])
    assert.deepEqual(first.current, { part: 'block0', start: 0, landing: 1 })
    assert.equal(find.marksFor('a'), first)
    find.next()
    assert.notEqual(find.marksFor('a'), first)
    assert.equal(find.marksFor('b'), other)
    assert.equal(find.marksFor('c'), undefined)
})
