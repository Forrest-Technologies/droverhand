import { privateInputActions } from '../src/privateInput.ts'
import { waitingResponseActions } from '../src/waitingResponseHandlers.ts'
import { sandboxManagementActions } from '../src/sandboxManagementHandlers.ts'
import { screenAccessActions } from '../src/screenAccessHandlers.ts'
import { computerScreenActions } from '../src/computerScreenHandlers.ts'
import { botPictureOptionsActions } from '../src/botPictureOptionsHandlers.ts'
import { modelConnectionActions } from '../src/modelConnectionHandlers.ts'
import { botDefaultsActions } from '../src/botDefaultsHandlers.ts'
import { decisionModelActions } from '../src/decisionModelHandlers.ts'
import { chatsModelActions } from '../src/chatsModelHandlers.ts'
import { memoryModelActions } from '../src/memoryModelsHandlers.ts'
import { botRoutineActions } from '../src/botRoutinesHandlers.ts'
import { botRuleActions } from '../src/botRulesHandlers.ts'
import { spaceRuleActions } from '../src/spaceRulesHandlers.ts'
import { botVoiceActions } from '../src/botVoiceHandlers.ts'
import { gitConnectionActions } from '../src/gitConnectionHandlers.ts'
import { voiceSettingsActions } from '../src/voiceSettingsHandlers.ts'
import { speechActions } from '../src/speechHandlers.ts'
import { phoneConnectionActions } from '../src/phoneConnectionHandlers.ts'
import { connectorActions } from '../src/connectorHandlers.ts'
import { botNotifyActions } from '../src/botNotifyHandlers.ts'
import { skillActions } from '../src/skillHandlers.ts'
import { starterTemplateActions } from '../src/starterTemplateHandlers.ts'
import { knowledgeActions } from '../src/knowledgeHandlers.ts'
import { sharedMemoryActions } from '../src/sharedMemoryHandlers.ts'
import { dreamActions } from '../src/dreamHandlers.ts'
import { contextActions } from '../src/contextHandlers.ts'
import { recentSearchActions } from '../src/recentSearchHandlers.ts'
import { botInitiativeActions } from '../src/botInitiativeHandlers.ts'
import { extensionActions } from '../src/extensionHandlers.ts'
import { catalogSettingsActions } from '../src/catalogSettingsHandlers.ts'
import { projectRemovalActions } from '../src/projectRemovalHandlers.ts'
import { libraryActions } from '../src/libraryHandlers.ts'
import { pageActions } from '../src/pagesHandlers.ts'
import { chatCardActions } from '../src/chatCardHandlers.ts'
import { systemStatusActions } from '../src/systemStatusHandlers.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { toolConnectionWrites } from '../src/toolConnectionHandlers.ts'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { pushActions } from '../src/pushHandlers.ts'
import { callActions } from '../src/callHandlers.ts'
import { botSandboxActions } from '../src/botSandboxHandlers.ts'
import { botModelFallbackActions } from '../src/botModelFallbacksHandlers.ts'
import { botTransferActions } from '../src/botTransferHandlers.ts'
import { memoryStore, refreshKey } from '../src/session.ts'

const password = 'correct-horse-battery'
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: 'space-b', kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function body(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => {
            const text = Buffer.concat(chunks).toString()
            resolve(text ? JSON.parse(text) : undefined)
        })
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', cookies = [] } = {}) {
    res.writeHead(status, {
        'content-type': type,
        'set-cookie': cookies,
    })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

function frame(seq, type, data, runId) {
    const stored = {
        seq,
        runId,
        type,
        data: JSON.stringify(data),
        createdAt: '2026-12-18T18:00:00.000Z',
    }
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(stored)}\n\n`
}

function clientFor(store, extras = {}) {
    return createApiTransport({ mode: 'device', store, ...extras })
}

test('sign-in, restore, bots, history, send, and cancel stay on one origin and one space', async () => {
    const seen = []
    let issued = 0
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname + url.search, headers: req.headers, payload })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            assert.equal(req.headers['x-xsrf-token'], 'anti')
            assert.match(req.headers.cookie, /XSRF-TOKEN=anti/)
            assert.equal(req.headers.authorization, undefined)
            if (payload.password !== password) {
                send(res, 400, payload.password, { type: 'text/plain' })
                return
            }
            send(res, 200, user, { cookies: ['Session=signed; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/native/session') {
            issued += 1
            send(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/native/refresh') {
            assert.equal(req.headers.authorization, undefined)
            assert.equal(req.headers.cookie, undefined)
            issued += 1
            send(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, user)
            return
        }
        if (req.headers.authorization !== `Bearer access-${issued}`) {
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname === '/api/spaces/space-a/bots') {
            send(res, 200, [
                {
                    id: 'bot-1',
                    name: 'Ada',
                    handle: 'ada',
                    status: 'ready',
                    model: 'sample',
                    parentBotId: null,
                    avatar: { emoji: '✦', liveFace: false },
                },
            ])
            return
        }
        if (url.pathname === '/api/spaces/space-b/bots') {
            send(res, 200, [{ id: 'bot-2', name: 'Bea', handle: 'bea', status: 'paused', model: 'sample' }])
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1') {
            send(res, 200, {
                id: 'thread-1',
                botId: 'bot-1',
                title: 'Notes',
                isShared: false,
                isMain: true,
                lastActivityAt: '2026-12-18T15:05:00.000Z',
                activeRunId: null,
            })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            assert.equal(url.searchParams.get('limit'), '50')
            send(res, 200, {
                hasEarlier: true,
                messages: [
                    {
                        id: 'message-1',
                        threadId: 'thread-1',
                        position: 1,
                        role: 'user',
                        parts: [{ kind: 'text', text: 'Hello' }],
                        createdAt: '2026-12-18T15:04:00.000Z',
                        authorUserId: 'user-1',
                    },
                    {
                        id: 'message-2',
                        threadId: 'thread-1',
                        position: 2,
                        role: 'assistant',
                        runId: 'run-1',
                        model: 'sample',
                        parts: [
                            { kind: 'text', text: 'Hi' },
                            { kind: 'source', url: 'https://example.com/a', text: 'Example' },
                        ],
                        createdAt: '2026-12-18T15:05:00.000Z',
                        reactions: [{ key: 'like', count: 1, mine: true }],
                    },
                ],
            })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/missing/messages/page') {
            send(res, 404, { title: 'That conversation is not available.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            assert.equal(payload.text, 'Hello')
            assert.equal(payload.whenBusy, 'queue')
            assert.equal(req.headers['time-zone'], Intl.DateTimeFormat().resolvedOptions().timeZone)
            assert.equal('timeZone' in payload, false)
            assert.deepEqual(payload.fileIds, ['file-1'])
            assert.deepEqual(payload.quote, { threadId: 'thread-1', messageId: 'message-1' })
            assert.equal(JSON.stringify(payload).includes(password), false)
            send(res, 200, {
                message: {
                    id: 'message-3',
                    role: 'user',
                    position: null,
                    steers: false,
                    parts: [{ kind: 'text', text: 'Hello' }],
                    createdAt: '2026-12-18T15:06:00.000Z',
                    authorUserId: 'user-1',
                },
                run: { id: 'run-9', status: 'queued' },
            })
            return
        }
        if (url.pathname === '/api/spaces/space-a/runs/run-9/cancel' && req.method === 'POST') {
            send(res, 200, { id: 'run-9', status: 'cancelled' })
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '')
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = memoryStore()
    const request = clientFor(store)
    try {
        await assert.rejects(
            request('login', { address: server.origin, email: user.email, password: 'nope' }),
            (error) => {
                assert.equal(error.message.includes('nope'), false)
                assert.equal(error.status, 400)
                return true
            },
        )
        const person = await request('login', { address: server.origin, email: user.email, password })
        assert.equal(person.account, user.email)
        assert.equal(person.sessionOnly, false)
        assert.deepEqual(
            person.spaces.map((space) => space.name),
            ['Alpha', 'Beta'],
        )
        assert.equal(JSON.stringify(person).includes(password), false)
        const saved = await store.get(refreshKey(server.origin))
        assert.equal(saved, 'refresh-1')
        assert.equal(await request('address'), server.origin)
        const bots = await request('bots', { account: person.account, space: 'space-a' })
        assert.equal(bots[0].emoji, '✦')
        const before = seen.length
        await assert.rejects(request('bots', { account: 'other@example.com', space: 'space-a' }), /another account/)
        assert.equal(seen.length, before)
        const history = await request('history', { account: person.account, space: 'space-a', thread: 'thread-1' })
        assert.equal(history.pageSize, 50)
        assert.equal(history.hasEarlier, true)
        assert.equal(history.messages[0].owned, true)
        assert.equal(history.messages[0].createdAt, '2026-12-18T15:04:00.000Z')
        assert.equal(history.messages[1].links[0].site, 'example.com')
        assert.equal(history.next, undefined)
        await assert.rejects(
            request('history', { account: person.account, space: 'space-a', thread: 'missing' }),
            (error) => error.status === 404 && !error.message.includes(password),
        )
        const sent = await request('send', {
            account: person.account,
            space: 'space-a',
            thread: 'thread-1',
            text: 'Hello',
            busy: 'queue',
            files: ['file-1'],
            quote: 'message-1',
        })
        assert.equal(sent.run, 'run-9')
        assert.equal(sent.message.pending, true)
        const stopped = await request('stop', { account: person.account, space: 'space-a', run: 'run-9' })
        assert.equal(stopped.status, 'cancelled')
        const other = await request('bots', { account: person.account, space: 'space-b' })
        assert.equal(other[0].id, 'bot-2')
        assert.equal(seen.some((call) => call.path === '/api/spaces/space-a/bots'), true)
        assert.equal(seen.filter((call) => call.path === '/api/spaces/space-b/bots').length, 1)
        await request('logout')
        assert.equal(await store.get(refreshKey(server.origin)), null)
        assert.equal(seen.at(-1).path, '/api/sign-out')
        const restored = clientFor(store)
        assert.equal(await restored('resume', { address: server.origin }), null)
    } finally {
        await server.close()
    }
})

test('a second origin never receives the first origin’s access token, and restore rotates it', async () => {
    const servers = await Promise.all([0, 1].map(() => serveOrigin()))
    const [alpha, beta] = servers
    const store = memoryStore()
    const request = clientFor(store)
    try {
        await request('login', { address: alpha.origin, email: user.email, password })
        await request('bots', { account: user.email, space: 'space-a' })
        assert.equal(alpha.seen.at(-1).headers.authorization, 'Bearer access-1')
        assert.equal(await request('resume', { address: beta.origin }), null)
        assert.equal(
            beta.seen.some((call) => call.headers.authorization === 'Bearer access-1'),
            false,
        )
        assert.equal(
            beta.seen.some((call) => JSON.stringify(call.headers.cookie ?? '').includes('alpha-session')),
            false,
        )
        assert.equal(await store.get(refreshKey(alpha.origin)), 'refresh-1')
        const again = clientFor(store)
        const person = await again('resume', { address: alpha.origin })
        assert.equal(person.account, user.email)
        const refresh = alpha.seen.find((call) => call.path === '/api/native/refresh')
        assert.equal(refresh.payload.refreshToken, 'refresh-1')
        assert.equal(refresh.headers.authorization, undefined)
        assert.equal(alpha.seen.at(-1).headers.authorization, 'Bearer access-2')
    } finally {
        await Promise.all(servers.map((server) => server.close()))
    }
})

test('run events resume after a drop, drop duplicates, and ignore another run’s ending', async () => {
    let streams = 0
    const waits = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname.endsWith('/events')) {
            streams += 1
            res.writeHead(200, { 'content-type': 'text/event-stream' })
            if (streams === 1) {
                assert.equal(req.headers['last-event-id'], '0')
                res.write(frame(1, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'Hel' }, 'run-1'))
                res.write(frame(1, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'XXX' }, 'run-1'))
                res.write(frame(2, 'run.completed', { status: 'completed' }, 'child-run'))
                res.end()
                return
            }
            assert.equal(req.headers['last-event-id'], '2')
            res.write(frame(2, 'run.completed', { status: 'completed' }, 'child-run'))
            res.write(frame(3, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'lo' }, 'run-1'))
            res.write(frame(4, 'tool.requested', { toolCallId: 'call-1', toolName: 'search', title: 'Search', arguments: '{}', effect: 'ask' }, 'run-1'))
            res.write(frame(5, 'tool.approval_requested', { toolCallId: 'call-1' }, 'run-1'))
            res.write(frame(6, 'run.completed', { status: 'completed', reason: 'Done.' }, 'run-1'))
            res.end()
            return
        }
        if (url.pathname.endsWith('/run-1') && req.method === 'GET') {
            send(res, 200, { status: 'running', lastEventSeq: 2 })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = clientFor(memoryStore(), {
        sleep: async (ms, signal) => {
            waits.push(ms)
            if (signal.aborted) throw signal.reason instanceof Error ? signal.reason : new Error('aborted')
        },
    })
    const activities = []
    try {
        await request('login', { address: server.origin, email: user.email, password })
        const end = await request(
            'watch',
            { account: user.email, space: 'space-a', thread: 'thread-1', run: 'run-1', subscription: 7 },
            (activity) => activities.push(activity),
        )
        assert.equal(end.status, 'completed')
        assert.equal(end.reason, 'Done.')
        assert.equal(streams, 2)
        assert.deepEqual(waits, [500])
        const texts = activities.map((activity) => activity.text)
        assert.equal(texts.includes('Hello'), true)
        assert.equal(texts.some((text) => text.includes('XXX') || text === 'HelHel'), false)
        assert.equal(activities.some((activity) => activity.reconnecting), true)
        const approval = activities.find((activity) => activity.tools[0]?.state === 'awaiting_approval')
        assert.equal(approval.tools[0].toolName, 'search')
        assert.equal(approval.tools[0].effect, 'ask')
    } finally {
        await server.close()
    }
})

test('a refused event stream is not retried, and leaving the space cancels it', async () => {
    let streams = 0
    let opened
    const ready = new Promise((resolve) => {
        opened = resolve
    })
    let closed = false
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname.endsWith('/missing/events')) {
            streams += 1
            send(res, 404, { title: 'That run is not available.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname.endsWith('/events')) {
            res.writeHead(200, { 'content-type': 'text/event-stream' })
            res.write(': keep-alive\n\n')
            opened()
            req.on('close', () => {
                closed = true
            })
            return
        }
        if (url.pathname.endsWith('/bots')) {
            send(res, 200, [])
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = clientFor(memoryStore(), { sleep: async () => assert.fail('retried a refusal') })
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(
            request('watch', { account: user.email, space: 'space-a', run: 'missing', subscription: 1 }),
            (error) => error.status === 404,
        )
        assert.equal(streams, 1)
        const watching = request('watch', {
            account: user.email,
            space: 'space-a',
            run: 'run-1',
            subscription: 2,
        }).then(
            () => ({ aborted: false }),
            (error) => ({ aborted: true, error }),
        )
        await ready
        await request('bots', { account: user.email, space: 'space-b' })
        const stopped = await watching
        assert.equal(stopped.aborted, true)
        assert.equal(stopped.error.name, 'AbortError')
        assert.equal(closed, true)
        await request('unwatch', { subscription: 2 })
    } finally {
        await server.close()
    }
})

test('all pilot actions are registered and an unknown action never reaches the network', async () => {
    const inventory = readFileSync(new URL('../gateway-inventory.md', import.meta.url), 'utf8')
    const actions = [...inventory.matchAll(/\| `([A-Za-z]+)` \|/g)].map((match) => match[1])
    assert.equal(new Set(actions).size, actions.length)
    assert.equal(actions.length, 92)
    const extraActions = new Set([
        'boardRepositories', 'connectBoardRepository', 'removeBoardRepository', 'confirmBoardPull',
        'enableBoardRepository',
        'projectBoard', 'configureBoard', 'setBoardPreference', 'createBoardCard', 'readBoardCard', 'editBoardCard', 'commentOnBoardCard',
        'unblockBoardCard', 'reviewBoardCard', 'projectsDesk', 'projectSettings', 'saveProjectSettings',
        'closeProjectPreview', 'closeProject', 'reopenProject', 'captures', 'createCapture', 'fileCapture',
        'discardCapture', 'fileWorkFromChat',
        ...botSandboxActions, ...botModelFallbackActions, ...botVoiceActions, ...botRuleActions, ...spaceRuleActions, ...botRoutineActions,
        'setBotPin', 'removeBot', 'toolChange', 'acceptToolChange', 'grantGroup', 'modelOptions',
        'saveAttachment', 'openHtmlPreview',
        'checkServer', 'setupStatus', 'createFirstAccount', 'registrationStatus', 'startRegistration', 'register',
        'requestPasswordReset', 'resetPassword', 'changePassword',
        ...toolConnectionWrites, 'toolCatalog', 'listApiOperations',
        ...starterTemplateActions,
        ...modelConnectionActions,
        ...decisionModelActions,
        ...memoryModelActions,
        ...chatsModelActions,
        ...botDefaultsActions,
        ...botTransferActions,
        ...privateInputActions,
        ...waitingResponseActions,
        ...screenAccessActions,
        ...computerScreenActions,
        'sandboxLiveScreen',
        ...sandboxManagementActions,
        'sandboxTerminal',
        ...botPictureOptionsActions,
        ...voiceSettingsActions,
        ...gitConnectionActions,
        ...speechActions,
        ...phoneConnectionActions,
        ...connectorActions,
        ...botNotifyActions,
        ...skillActions,
        ...knowledgeActions,
        ...sharedMemoryActions,
        ...dreamActions,
        ...contextActions,
        ...recentSearchActions,
        ...botInitiativeActions,
        ...extensionActions,
        ...catalogSettingsActions,
        ...projectRemovalActions,
        ...libraryActions,
        ...pageActions,
        ...chatCardActions,
        ...systemStatusActions,
        'startChat', 'yourChats', 'providerLimits',
        'spaceThemes', 'deviceTheme', 'keepBotPrivate',
        'fileStorage', 'testFileStorage', 'saveFileStorage',
    ])
    assert.equal(new Set(implementedActions).size, implementedActions.length)
    for (const action of extraActions) {
        assert.ok(implementedActions.includes(action), action)
        assert.ok(!actions.includes(action), action)
    }
    for (const action of implementedActions) {
        if (pushActions.includes(action) || callActions.includes(action) || extraActions.has(action)) continue
        assert.equal(actions.includes(action), true)
    }
    let calls = 0
    const request = createApiTransport({
        mode: 'browser',
        fetch: async () => {
            calls += 1
            throw new Error('network')
        },
    })
    assert.deepEqual(actions.filter(action => !implementedActions.includes(action)), [])
    await assert.rejects(request('unknownPilotAction', { account: 'ada@example.com', space: 'space-a' }), /no HTTP mapping/)
    assert.equal(calls, 0)
})

async function serveOrigin() {
    let issued = 0
    const seen = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        const record = { method: req.method, path: url.pathname, headers: req.headers, payload }
        seen.push(record)
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: [`XSRF-TOKEN=${issued}; Path=/`] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user, { cookies: ['Session=alpha-session; Path=/'] })
            return
        }
        if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
            issued += 1
            send(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session' || url.pathname.endsWith('/bots')) {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, url.pathname.endsWith('/bots') ? [] : user)
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen }
}
