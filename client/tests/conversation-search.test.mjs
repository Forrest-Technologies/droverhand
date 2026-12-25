import assert from 'node:assert/strict'
import test from 'node:test'
import { createConversationSearch, searchPause, settledAfter } from '../src/conversationSearch.ts'
import { ApiError } from '../src/http.ts'
import { dayProblem, filterArgs, filterChips, noFilters } from '../src/searchFilters.ts'
import { recentRows, resultRows, searchState } from '../src/searchResults.ts'

const bots = [{ id: 'scout', name: 'River scout', handle: 'scout' }, { id: 'desk', name: 'Harbor desk', handle: 'desk' }]
const chat = { isMain: false, isShared: false, lastActivityAt: '2026-12-20T10:00:00Z' }
const threads = [
    { ...chat, id: 'main', botId: 'scout', isMain: true },
    { ...chat, id: 'side', botId: 'desk', title: 'River notes' },
    { ...chat, id: 'shared', botId: 'desk', title: 'River for all', isShared: true },
    { ...chat, id: 'other', botId: 'scout', title: 'Lunch' },
]
const hit = (n, more) => ({
    messageId: 'm' + n, threadId: 'side', botId: 'desk', botName: 'Harbor desk', threadTitle: 'River notes', inMainConversation: false,
    fromBot: true, sentAt: '2026-12-20T10:00:00Z', snippet: 'the river plan', matches: [{ start: 4, length: 5 }], delegated: false, ...more,
})
const answer = (hits = [], more) => ({ hits, indexed: true, window: 0, ...more })
const settle = async () => { for (let turn = 0; turn < 12; turn++) await Promise.resolve() }

/** A sample server whose answers are given by hand, and a clock that a test moves. */
function sample() {
    const sent = []
    const timers = new Set()
    let clock = 0
    const search = createConversationSearch({
        changed() {},
        now: () => Date.parse('2026-12-23T12:00:00Z'),
        later(run, delay) {
            const timer = { run, at: clock + delay }
            timers.add(timer)
            return () => timers.delete(timer)
        },
        request: (action, args) => new Promise((resolve, reject) => sent.push({ action, args, resolve, reject })),
    })
    return {
        search, sent,
        asked: action => sent.filter(call => call.action === action),
        async pass(time) {
            clock += time
            for (const timer of [...timers].filter(({ at }) => at <= clock)) {
                timers.delete(timer)
                timer.run()
            }
            await settle()
        },
        /** Answers the oldest call of an action that still waits. */
        async reply(action, value) {
            await settle()
            const call = sent.find(call => call.action === action && !call.over)
            call.over = true
            if (value instanceof Error) call.reject(value)
            else call.resolve(value)
            await settle()
        },
        async find(query, value) {
            search.type(query)
            await this.pass(searchPause)
            await this.reply('search', value)
        },
        rows: () => resultRows(search.view, bots, threads),
        state: () => searchState(search.view, resultRows(search.view, bots, threads)),
    }
}
const kinds = rows => rows.map(row => row.kind === 'heading' ? row.title : row.key)

test('typing waits, sends one search at a time and drops the answers to older words', async () => {
    const { search, asked, pass, reply, state } = sample()
    search.type('ri')
    await pass(searchPause - 1)
    search.type('riv')
    await pass(searchPause - 1)
    assert.equal(asked('search').length, 0)
    assert.equal(state().words, 'Searching.')
    await pass(1)
    assert.deepEqual(asked('search')[0].args, { query: 'riv' })
    search.type('rive')
    await pass(searchPause)
    search.type('river')
    await pass(searchPause)
    assert.equal(asked('search').length, 1, 'the server is still busy with the first one')
    await reply('search', answer([hit(1)]))
    assert.equal(search.view.phase, 'searching')
    assert.deepEqual(search.view.messages.rows, [])
    assert.deepEqual(asked('search').map(call => call.args.query), ['riv', 'river'])
    await reply('search', answer([hit(2)]))
    assert.deepEqual(search.view.messages.rows.map(row => row.messageId), ['m2'])
    search.type('river ')
    await pass(searchPause)
    assert.equal(asked('search').length, 2, 'a space at the end asks nothing new')
})

test('Groups bots conversations and messages', async () => {
    const it = sample()
    it.search.type('river')
    assert.deepEqual(kinds(it.rows()), ['Bots', 'bot:main', 'Conversations', 'conversation:side', 'conversation:shared'],
        'what is already here shows before the server answers')
    await it.pass(searchPause)
    await it.reply('search', answer([hit(1)], { older: { sentAt: 'x', messageId: 'm1' } }))
    assert.deepEqual(kinds(it.rows()).slice(-3), ['Messages', 'message:m1', 'more:messages'])
    assert.equal(it.state().words, 'More than 4 results.')
    await it.find('plan', answer([hit(1)]))
    assert.deepEqual(kinds(it.rows()), ['message:m1'], 'one section needs no heading')
    assert.equal(it.state().words, '1 result.')
})

test('Delegation hit uses work route', async () => {
    const it = sample()
    await it.find('plan', answer([hit(1, { delegated: true, rootBotId: 'scout', threadId: 'work' }), hit(2, { delegated: true })]))
    assert.deepEqual(it.rows().map(row => row.place), ['Delegated work for River scout', 'Delegated work'])
    const opened = it.search.openMessage(it.rows()[0].hit)
    assert.deepEqual(it.asked('thread')[0].args, { thread: 'work' })
    await it.reply('thread', { id: 'work' })
    assert.deepEqual(await opened, { thread: { id: 'work' }, message: 'm1', words: 'plan' })
    assert.equal(it.search.view.opened, 'message:m1')
})

test('Zero hits with active filters sets FilteredToNothing and ClearFilters recovers', async () => {
    const it = sample()
    await it.find('plan', answer())
    assert.deepEqual(it.state(), { kind: 'nothing', words: 'No results for "plan".' })
    it.search.filter({ ...noFilters, mine: true })
    await it.pass(searchPause)
    assert.equal(it.asked('search')[1].args.mine, true)
    await it.reply('search', answer())
    assert.deepEqual(filterChips(it.search.view.filters).map(chip => chip.label), ['Mine only'])
    assert.deepEqual(it.state(), { kind: 'filtered', words: 'No results for "plan" with these filters.' })
    it.search.clearFilters()
    await it.reply('search', answer([hit(1)]))
    assert.deepEqual(it.asked('search')[2].args, { query: 'plan' })
    assert.equal(it.state().kind, 'found')
})

test('filters say what they do, ask for it, and go one by one', () => {
    const now = new Date(2026, 11, 23, 12).getTime()
    const filters = {
        bots: bots.map(({ id, name }) => ({ id, name })), project: { id: 'p', name: 'Trail' }, date: 'custom',
        since: '2026-12-01', until: '2026-12-02', from: 'Person', mine: true,
    }
    assert.deepEqual(filterChips(filters).map(chip => chip.label),
        ['River scout', 'Harbor desk', 'Trail', 'Since 2026-12-01', 'Until 2026-12-02', 'From me', 'Mine only'])
    assert.deepEqual(filterArgs(filters, now), {
        bots: ['scout', 'desk'], project: 'p', from: 'Person', mine: true,
        since: new Date(2026, 11, 1).toISOString(), until: new Date(new Date(2026, 11, 3).getTime() - 1).toISOString(),
    })
    let left = filters
    while (filterChips(left).length) left = filterChips(left)[0].without
    assert.deepEqual(filterArgs(left, now), {})
    assert.equal(left.date, 'any')
    assert.deepEqual(filterArgs({ ...noFilters, date: 'week' }, now), { since: new Date(now - 7 * 86_400_000).toISOString() })
    assert.equal(dayProblem('2026-02-30'), 'Write the date as YYYY-MM-DD.')
    assert.equal(dayProblem(''), undefined)
    assert.deepEqual(filterArgs({ ...noFilters, date: 'custom', since: '2026-1' }, now), {})
})

test('filters narrow the conversations that are already here', () => {
    const it = sample()
    it.search.type('river')
    const local = filters => {
        it.search.filter({ ...noFilters, ...filters })
        return kinds(it.rows()).filter(key => key.includes(':'))
    }
    assert.deepEqual(local({ mine: true }), ['conversation:side'])
    assert.deepEqual(local({ bots: [bots[0]] }), [])
    assert.deepEqual(local({ from: 'Bot' }), [])
    assert.deepEqual(local({ date: 'custom' }), ['bot:main', 'conversation:side', 'conversation:shared'], 'a range with no day asks nothing')
})

test('a failed search says the server sentence, and only a search that can work again offers it', async () => {
    const it = sample()
    const busy = 'Too many conversation searches are running right now. Try again in a moment.'
    await it.find('river', new ApiError(429, busy))
    assert.deepEqual(it.state(), { kind: 'failed', words: 'DroverHand could not search. ' + busy })
    assert.equal(it.search.view.problem.again, true)
    it.search.retry()
    await it.reply('search', answer([hit(1)]))
    assert.equal(it.state().kind, 'found')
    await it.find('x'.repeat(300), new ApiError(400, 'Search for at most 200 characters.'))
    assert.equal(it.asked('search').at(-1).args.query.length, 300, 'the server decides how long is too long')
    assert.equal(it.search.view.problem.again, false)
})

test('older results follow with the same question, and a space still being indexed says how far it looked', async () => {
    const it = sample()
    const older = { sentAt: 'x', messageId: 'm1', rank: 0.5 }
    it.search.filter({ ...noFilters, date: 'week' })
    await it.find('zebra', answer([], { indexed: false, window: 2000, older }))
    assert.deepEqual(it.rows().map(row => row.title), ['Search older messages'])
    assert.match(it.state().words, /Searched your newest 2,000 messages\.$/)
    let paging = it.search.older()
    await settle()
    assert.deepEqual(it.asked('search')[1].args, { ...it.asked('search')[0].args, before: older })
    await it.reply('search', new Error('Offline.'))
    assert.equal(await paging, undefined)
    assert.equal(it.rows().at(-1).problem, 'DroverHand could not search. Offline.')
    paging = it.search.older()
    await settle()
    await it.reply('search', answer([hit(1)], { indexed: false, window: 2000 }))
    assert.equal(await paging, 'message:m1')
    assert.match(it.state().words, /^1 result\. Searched your newest 4,000 messages\.$/)
})

const projects = n => Array.from({ length: n }, (_, at) => ({ projectId: 'p' + at, name: 'Trail ' + at }))
const file = { fileId: 'f1', projectId: 'p1', projectName: 'Trail 1', fileName: 'map.pdf', sizeBytes: 2048 }

test('Project and file hits are mapped and count as found when there are no messages', async () => {
    const it = sample()
    await it.find('trail', answer([], { projects: { rows: projects(1), total: 1 }, files: { rows: [file], total: 1 } }))
    assert.deepEqual(kinds(it.rows()), ['Projects', 'project:p0', 'Project files', 'file:f1'])
    assert.deepEqual(it.state(), { kind: 'found', words: '2 results.' })
})

const chatFile = {
    fileId: 'c1', threadId: 'side', messageId: 'm1', botId: 'desk', botName: 'Harbor desk',
    fileName: 'trail.md', sizeBytes: 12, sharedAt: '2026-12-20T10:00:00Z', inMainConversation: false,
}

test('Conversation file hits are listed and count as found', async () => {
    const it = sample()
    await it.find('trail', answer([], { chatFiles: { rows: [chatFile], total: 1 } }))
    assert.deepEqual(kinds(it.rows()), ['chat-file:c1'])
    assert.deepEqual(it.state(), { kind: 'found', words: '1 result.' })
})

test('Show more appends the next page and stops at the total', async () => {
    const it = sample()
    await it.find('trail', answer([], { projects: { rows: projects(10), total: 12 } }))
    assert.equal(it.state().words, '12 results.')
    assert.deepEqual([it.rows().at(-1).title, it.rows().at(-1).label], ['Show 2 more projects', 'Show 2 more'])
    let more = it.search.moreProjects()
    await settle()
    assert.deepEqual(it.asked('search')[1].args, { query: 'trail', project: undefined, more: 'projects', skip: 10 })
    assert.deepEqual([it.rows().at(-1).label, it.rows().at(-1).busy], ['Loading more projects.', true])
    await it.reply('search', new Error('Offline.'))
    assert.equal(it.rows().at(-1).problem, 'DroverHand could not load more projects. Offline.')
    more = it.search.moreProjects()
    await settle()
    await it.reply('search', answer([], { projects: { rows: projects(12).slice(10), total: 12 } }))
    assert.equal(await more, 'project:p10')
    assert.equal(it.rows().length, 12)
    await it.search.moreProjects()
    assert.equal(it.asked('search').length, 3)
})

const recent = (...words) => words.map(query => ({ id: 'id ' + query, query }))
const words = search => search.view.recent.map(row => row.query)

test('Recent searches load record remove and clear through the server', async () => {
    const it = sample()
    const { search } = it
    search.open()
    search.open()
    assert.equal(it.asked('recentSearches').length, 1)
    await it.reply('recentSearches', recent('trail', 'lunch'))
    await it.find('Lunch', answer([hit(1)]))
    assert.equal(it.asked('recordSearch').length, 0)
    await it.pass(settledAfter)
    assert.deepEqual(it.asked('recordSearch')[0].args, { query: 'Lunch' })
    await it.reply('recordSearch', recent('Lunch')[0])
    assert.deepEqual(words(search), ['Lunch', 'trail'], 'the same words move to the top')
    search.submit()
    await settle()
    assert.equal(it.asked('recordSearch').length, 1, 'it is at the top already')
    search.removeRecent(search.view.recent[1])
    assert.deepEqual(words(search), ['Lunch'])
    await settle()
    assert.deepEqual(it.asked('removeRecentSearch')[0].args, { id: 'id trail' })
    await it.reply('removeRecentSearch')
    search.clearRecents()
    assert.deepEqual(words(search), [])
    await settle()
    await it.reply('clearRecentSearches', new Error('Offline.'))
    assert.deepEqual(words(search), ['Lunch'])
    assert.equal(search.view.recentProblem.text, 'DroverHand could not clear recent searches. Offline.')
    search.view.recentProblem.retry()
    await settle()
    await it.reply('clearRecentSearches')
    assert.deepEqual([words(search), search.view.recentProblem], [[], undefined])
})

test('recent searches that did not load are asked for at the next focus', async () => {
    const it = sample()
    it.search.open()
    await it.reply('recentSearches', new Error('Offline.'))
    assert.equal(it.search.view.recentProblem, undefined)
    it.search.open()
    await it.reply('recentSearches', recent('trail'))
    assert.deepEqual(words(it.search), ['trail'])
})

const shown = search => recentRows(search.view).map(row => row.kind === 'recent' ? row.row.query : row.label)

test('the eight newest searches show', async () => {
    const it = sample()
    it.search.open()
    await it.reply('recentSearches', recent(...'abcdefgh'))
    assert.deepEqual(shown(it.search), [...'abcdefgh'], 'the server has no more')
    it.search.searchFor('river')
    await settle()
    await it.reply('recordSearch', recent('river')[0])
    assert.deepEqual(shown(it.search), ['river', ...'abcdefg', 'Show all'])
})

test('Show all reveals the rest, and a failure gives the button back', async () => {
    const it = sample()
    const { search } = it
    search.open()
    await it.reply('recentSearches', recent(...'abcdefghi'))
    assert.deepEqual(shown(search), [...'abcdefgh', 'Show all'])
    let first = search.showAllRecents()
    assert.deepEqual([shown(search).at(-1), it.asked('recentSearches').length], ['Loading recent searches.', 1])
    await it.reply('recentSearches', new Error('Offline.'))
    assert.equal(await first, undefined)
    const button = recentRows(search.view).at(-1)
    assert.deepEqual([button.label, button.busy, button.problem], ['Show all', false, 'DroverHand could not load more recent searches. Offline.'])

    // A row that goes while the answer is on its way does not come back with it.
    first = search.showAllRecents()
    await settle()
    assert.deepEqual(it.asked('recentSearches').at(-1).args, { all: true })
    search.removeRecent(search.view.recent[1])
    assert.deepEqual(shown(search), [...'acdefghi', 'Loading recent searches.'])
    await it.reply('recentSearches', recent(...'abcdefghijkl'))
    assert.equal(await first, 'recent:id j')
    assert.deepEqual(shown(search), [...'acdefghijkl'])
    await it.reply('removeRecentSearch', new Error('Offline.'))
    assert.deepEqual(shown(search), [...'abcdefghijkl'], 'a failed remove puts it back at its place')

    // Closing the search goes back to eight.
    search.close()
    search.open()
    assert.deepEqual(shown(search), [...'abcdefgh', 'Show all'])
    first = search.showAllRecents()
    search.clearRecents()
    assert.deepEqual(shown(search), [])
    await it.reply('recentSearches', recent(...'abcdefghijkl'))
    assert.deepEqual([await first, shown(search)], [undefined, []], 'an answer from before does not bring them back')
    await it.reply('clearRecentSearches', new Error('Offline.'))
    assert.deepEqual(shown(search), [...'abcdefgh', 'Show all'])
    search.view.recentProblem.retry()
    await it.reply('clearRecentSearches')
    assert.deepEqual([shown(search), search.view.recentMore], [[], false])
})

test('A failed record does not fail the search', async () => {
    const it = sample()
    it.search.type('river')
    it.search.submit()
    await settle()
    await it.reply('recordSearch', new Error('Offline.'))
    await it.reply('search', answer([hit(1)]))
    assert.equal(it.state().kind, 'found')
    assert.equal(it.search.view.recentProblem, undefined)
})

test('A failed remove puts the row back and says why', async () => {
    const it = sample()
    it.search.open()
    await it.reply('recentSearches', recent('one', 'two', 'three'))
    it.search.removeRecent(it.search.view.recent[1])
    await settle()
    await it.reply('removeRecentSearch', new Error('Offline.'))
    assert.deepEqual(words(it.search), ['one', 'two', 'three'])
    assert.equal(it.search.view.recentProblem.text, 'DroverHand could not remove that search. Offline.')
    it.search.view.recentProblem.retry()
    await settle()
    await it.reply('removeRecentSearch', new ApiError(404, 'Not Found'))
    assert.deepEqual([words(it.search), it.search.view.recentProblem], [['one', 'three'], undefined], 'a row that is gone is removed')
})

test('Changing space empties recent searches at once', async () => {
    const it = sample()
    it.search.open()
    await it.reply('recentSearches', recent('trail'))
    await it.find('river', answer([hit(1)]))
    it.search.submit()
    it.search.type('river plan')
    await it.pass(searchPause)
    it.search.reset()
    assert.deepEqual([it.search.view.recent, it.search.view.query, it.rows()], [[], '', []])
    await it.reply('recordSearch', recent('river')[0])
    await it.reply('search', answer([hit(2)]))
    assert.deepEqual([it.search.view.recent, it.search.view.messages.rows], [[], []], 'late answers change nothing')
})

test('No query reaches device settings', async () => {
    const it = sample()
    it.search.open()
    await it.find('river', answer([hit(1)]))
    it.search.submit()
    await settle()
    const known = new Set(['search', 'recentSearches', 'recordSearch', 'thread'])
    assert.deepEqual(it.sent.filter(call => !known.has(call.action)), [], 'the search asks only the server')
})

test('a newer click or new words win over a conversation that is still opening', async () => {
    const it = sample()
    await it.find('plan', answer([hit(1), hit(2, { threadId: 'main' })]))
    const [first, second] = it.rows().map(row => row.hit)
    const late = it.search.openMessage(first)
    const wanted = it.search.openMessage(second)
    await it.reply('thread', { id: 'side' })
    await it.reply('thread', { id: 'main' })
    assert.equal(await late, undefined)
    assert.equal((await wanted).thread.id, 'main')
    const failed = it.search.openMessage(first)
    await it.reply('thread', new Error('Offline.'))
    assert.equal(await failed, undefined)
    assert.equal(it.search.view.openProblem.text, 'Offline.')
})
