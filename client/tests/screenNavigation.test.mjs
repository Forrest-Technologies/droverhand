import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { browserHistory } from '../src/browserHistory.ts'
import {
    chatPath, connections, crewPath, knowledgePath, linkedChat, projectPath, readScreen, recordsPath, settingsPath, tabs, workspaceNavigation,
} from '../src/screenRoutes.ts'

const bot = randomUUID()
const thread = randomUUID()
const project = randomUUID()

test('a project file has an address, and anything else in its place opens nothing', () => {
    const file = randomUUID()
    assert.equal(projectPath(project), '/projects/' + project)
    assert.equal(projectPath(project, file), '/projects/' + project + '/files/' + file)
    assert.deepEqual(readScreen(projectPath(project, file)), { tab: 'Projects', project, file })
    assert.equal(projectPath(project, '../settings'), '/projects/' + project)
    for (const end of ['/files', '/files/map.pdf', '/files/' + file + '/more', '/file/' + file])
        assert.equal(readScreen('/projects/' + project + end), undefined)
})

test('workspace addresses and legacy bookmarks choose the same screen', () => {
    for (const tab of tabs) assert.equal(readScreen('/' + tab.toLowerCase()).tab, tab)
    for (const [section, path] of Object.entries(connections))
        assert.deepEqual(readScreen(path), { tab: 'Connections', section })
    for (const [path, canonical] of [
        ['/models', '/connections'], ['/tools', '/connections/tools'], ['/git', '/connections/git'],
        ['/tools/phone', '/connections/phone'], ['/extensions', '/connections/extensions'],
        ['/bots', '/crew'], ['/bots/new', '/crew/new'], ['/bots/' + bot, crewPath(bot, 'edit')],
        ['/bots/' + bot + '/initiative', crewPath(bot, 'initiative')],
        ['/bots/' + bot + '/sandbox', crewPath(bot, 'console')],
        ['/talk/' + bot + '/screen', crewPath(bot, 'console')],
        ['/threads/' + thread, chatPath(thread)], ['/projects/' + project + '/', '/projects/' + project],
    ]) {
        assert.ok(readScreen(path), path)
        assert.deepEqual(readScreen(path), readScreen(canonical))
    }
    for (const name of ['status', 'usage', 'voice', 'instructions', 'rules', 'approvals', 'routines', 'bot-defaults']) {
        const screen = readScreen('/' + name)
        assert.equal(screen.tab, 'Settings')
        assert.equal(settingsPath(screen.panel), '/settings/' + name)
    }
    for (const records of ['Chats', 'Files', 'Memory'])
        assert.equal(readScreen(recordsPath(bot, records)).records, records)
    assert.equal(readScreen('/talk/' + bot + '/side/new').create, true)
    for (const path of ['/', '/sign-in', '/setup', '/setup/model', '/setup/bot'])
        assert.equal(readScreen(path).tab, 'Chats')
})

test('a bot skills link names exactly one bot in Crew', () => {
    const path = crewPath(bot, 'skills')
    assert.equal(path, '/crew/' + bot + '/skills')
    assert.deepEqual(readScreen(path), { tab: 'Crew', bot, view: 'skills' })
    assert.equal(readScreen(path + '/more'), undefined)
    assert.equal(readScreen('/crew/not-an-id/skills'), undefined)
    assert.equal(crewPath('../settings', 'skills'), '/crew')
})

test('a knowledge page has one address, and an address that names no page opens nothing', () => {
    const base = randomUUID(), page = randomUUID()
    for (const place of [{}, { base }, { base, page }])
        assert.deepEqual(readScreen(knowledgePath(place)), { tab: 'Knowledge', ...place })
    assert.equal(knowledgePath({ base, page }), `/knowledge/${base}/${page}`)
    assert.equal(knowledgePath({ base: 'private text', page }), '/knowledge')
    assert.equal(knowledgePath({ base, page: 'private text' }), '/knowledge/' + base)
    for (const path of [`/knowledge/${base}/not-an-id`, `/knowledge/${base}/${page}/edit`, '/knowledge/private text', '/knowledge?query=plan'])
        assert.equal(readScreen(path), undefined, path)
})

test('links cannot supply an origin, a space, content, credentials or unvalidated IDs', () => {
    for (const path of [
        '//example.invalid/chats', 'https://example.invalid/chats', 'javascript:alert()', '/chats//',
        '/tools?ticket=' + randomUUID(), '/settings#message', '/chats/' + thread + '/extra',
        '/chats/%2e%2e', '/chats/00000000-0000-0000-0000-000000000000', '/projects/../settings',
        '/spaces/' + randomUUID() + '/chats/' + thread, '/talk/' + bot + '/side/%2f' + thread,
        '/talk/' + bot + '/work/not-an-id/' + thread, '/bots/' + bot + '/wrong', '/settings/' + 'x'.repeat(2049),
        '/api/session', '/share', '/dev/gallery',
    ]) assert.equal(readScreen(path), undefined)
    assert.equal(chatPath('private text'), '/chats')
    assert.equal(crewPath('private text', 'edit'), '/crew')
    assert.equal(recordsPath('private text', 'Files'), '/chats')
})

test('legacy and direct chats require matching server rows and never create a main thread', async () => {
    const main = { id: randomUUID(), botId: bot, isMain: true }
    const side = { id: thread, botId: bot, projectId: project }
    const request = async (action, args) => {
        if (action === 'bots') return [{ id: bot }]
        if (action === 'inbox') return [main]
        assert.equal(action, 'thread')
        assert.deepEqual(args, { thread })
        return side
    }
    const resolve = path => linkedChat(readScreen(path), request)
    for (const path of [
        chatPath(thread), '/threads/' + thread, '/talk/' + bot + '/side/' + thread,
        '/projects/' + project + '/chat/' + bot + '/' + thread,
        '/talk/' + randomUUID() + '/work/' + bot + '/' + thread,
    ]) assert.equal((await resolve(path)).thread, side)
    for (const suffix of ['', '/summary', '/activity', '/activity/' + randomUUID()])
        assert.equal((await resolve('/talk/' + bot + suffix)).thread, main)
    assert.ok((await resolve('/talk/' + randomUUID())).unavailable)
    assert.ok((await resolve('/projects/' + randomUUID() + '/chat/' + bot + '/' + thread)).unavailable)
    side.botId = randomUUID()
    assert.ok((await resolve('/talk/' + bot + '/side/' + thread)).unavailable)
    side.id = randomUUID()
    assert.ok((await resolve(chatPath(thread))).unavailable)
    const denied = await linkedChat(readScreen(chatPath(thread)), async (action, args) => {
        if (action === 'thread') throw new Error('Refused')
        return request(action, args)
    })
    assert.deepEqual(denied, { crew: [{ id: bot }], list: [main], unavailable: true })
})

test('history scrubs query and fragment, deduplicates visits and preserves Forward across an editor prompt', () => {
    const location = { origin: 'https://sample.example.test:8080', pathname: '/threads/' + thread, search: '?token=' + randomUUID(), hash: '#private' }
    const entries = []
    let pop
    const history = {
        state: null,
        replaceState(state, title, path) {
            this.state = state
            entries[state.step] = path
            Object.assign(location, { pathname: path, search: '', hash: '' })
        },
        pushState(state, title, path) {
            entries.length = state.step
            this.replaceState(state, title, path)
        },
        go(delta) {
            const step = this.state.step + delta
            this.state = { step }
            location.pathname = entries[step]
            pop()
        },
    }
    const navigation = browserHistory({
        location, history, document: {},
        addEventListener: (_, handler) => { pop = handler },
        removeEventListener: (_, handler) => { assert.equal(pop, handler); pop = undefined },
    })
    assert.equal(navigation.link(thread), location.origin + chatPath(thread))
    assert.equal(navigation.link('private text'), undefined)
    assert.equal(location.search + location.hash, '')
    navigation.write(chatPath(thread), true)
    navigation.write('/projects')
    navigation.write('/projects')
    navigation.write('/projects/' + project)
    const seen = []
    let discard
    const stop = navigation.listen(next => { discard = next }, path => seen.push(path))
    history.go(-1)
    assert.deepEqual(history.state, { step: 2 })
    assert.deepEqual(seen, [])
    discard()
    assert.deepEqual(seen, ['/projects'])
    history.go(1)
    discard()
    assert.deepEqual(seen, ['/projects', '/projects/' + project])
    assert.deepEqual(entries, [chatPath(thread), '/projects', '/projects/' + project])
    navigation.write('//example.invalid')
    assert.equal(location.pathname, '/not-found')
    stop()
    assert.equal(pop, undefined)
})

test('More follows direct addresses without changing the device choice on departure', async () => {
    const { createChatTyping, handleTyping } = await import('../src/chatTyping.ts')
    const { memoryStore } = await import('../src/session.ts')
    const store = memoryStore()
    const prefs = createChatTyping(store)
    const places = ['Projects', 'Files', 'Pages', 'Knowledge', 'Crew', 'Skills', 'Connections', 'Computers']
    const read = async () => (await handleTyping(createChatTyping(store), 'owner')).moreOpen
    assert.equal(await read(), false)
    for (const saved of [true, false]) {
        await handleTyping(prefs, 'owner', { moreOpen: saved })
        await handleTyping(prefs, 'owner', { sidebar: 'Narrow' })
        assert.equal(await read(), saved)
        for (const name of places) {
            const { tab } = readScreen('/' + name.toLowerCase())
            const view = workspaceNavigation(tab, true, saved)
            assert.deepEqual(view.places, places)
            assert.equal(view.current, name)
            assert.equal(view.expanded, true)
        }
        assert.equal(workspaceNavigation(readScreen('/connections/tools').tab, true, saved).current, 'Connections')
        for (const tab of ['Settings', 'Chats']) {
            const view = workspaceNavigation(tab, true, await read())
            assert.equal(view.current, undefined)
            assert.equal(view.expanded, saved)
        }
    }
    await assert.rejects(handleTyping(prefs, 'owner', { moreOpen: 'yes' }), /More/)
})
