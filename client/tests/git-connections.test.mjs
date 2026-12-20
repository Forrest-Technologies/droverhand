import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { GitConnectionProblem } from '../src/gitConnections.ts'
import {
    gitConnectionActions,
    gitConnectionSpaceBound,
    handleGitConnections,
} from '../src/gitConnectionHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    account: '22222222-2222-4222-8222-222222222222',
    attempt: '33333333-3333-4333-8333-333333333333',
    bot: '44444444-4444-4444-8444-444444444444',
    otherBot: '55555555-5555-4555-8555-555555555555',
}

const gitBase = `/api/spaces/${ids.space}/git`
const accountsBase = `${gitBase}/accounts`
const oneAccount = `${accountsBase}/${ids.account}`
const signInBase = `${gitBase}/sign-in`
const oneAttempt = `${signInBase}/${ids.attempt}`
const botGitPath = `/api/spaces/${ids.space}/bots/${ids.bot}/git`
const scope = { account: 'owner@example.com', space: ids.space }
const token = `ghp_test_${crypto.randomUUID().replaceAll('-', '')}`

function hostSummary(extras = {}) {
    return {
        kind: 'github',
        displayName: 'GitHub',
        gitHost: 'github.com',
        setupProblem: null,
        installAddress: 'https://github.com/apps/droverhand/installations/new',
        acceptsPersonalAccess: true,
        clientSecret: 'server-only-secret',
        ...extras,
    }
}

function wireAccount(extras = {}) {
    return {
        id: ids.account,
        host: 'github',
        hostName: 'GitHub',
        login: 'acme',
        kind: 'organization',
        usesPersonalAccess: false,
        label: null,
        isPersonal: false,
        connectedBy: 'Owner',
        connectedAt: '2026-12-19T10:00:00Z',
        bots: [
            {
                botId: ids.bot,
                botName: 'Builder',
                access: 'write',
                repositories: ['website'],
                credential: token,
            },
        ],
        accessToken: token,
        tokenSecretId: '66666666-6666-4666-8666-666666666666',
        ...extras,
    }
}

const projectedAccount = {
    id: ids.account,
    host: 'github',
    hostName: 'GitHub',
    login: 'acme',
    kind: 'organization',
    usesPersonalAccess: false,
    label: null,
    isPersonal: false,
    connectedBy: 'Owner',
    connectedAt: '2026-12-19T10:00:00Z',
    bots: [
        {
            botId: ids.bot,
            botName: 'Builder',
            access: 'write',
            repositories: ['website'],
        },
    ],
}

function problem(status, title) {
    return Response.json({ status, title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(routes, { role = 'admin', mode = 'browser', store } = {}) {
    const calls = []
    const request = createApiTransport({
        mode,
        store,
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role },
                    ],
                })
            }
            if (path === '/api/native/session') {
                return Response.json({
                    accessToken: 'native-access',
                    refreshToken: 'native-refresh',
                    expiresIn: 600,
                })
            }
            if (path === '/api/sign-out') return new Response(null, { status: 204 })
            const route = `${init.method} ${path}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('all Git connection actions are registered on implementedActions', () => {
    assert.equal(gitConnectionActions.length, 9)
    for (const action of gitConnectionActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }
})

test('gitOverview projects hosts, accounts, bots and personalAccessIsPrivate and strips extra fields', async () => {
    const { request, calls } = await signedIn({
        [`GET ${gitBase}`]: () =>
            Response.json({
                hosts: [hostSummary()],
                accounts: [wireAccount()],
                personalAccessIsPrivate: true,
                token,
            }),
    })
    const overview = await request('gitOverview', scope)
    assert.deepEqual(overview, {
        hosts: [
            {
                kind: 'github',
                displayName: 'GitHub',
                gitHost: 'github.com',
                setupProblem: null,
                installAddress: 'https://github.com/apps/droverhand/installations/new',
                acceptsPersonalAccess: true,
            },
        ],
        accounts: [projectedAccount],
        personalAccessIsPrivate: true,
    })
    assert.deepEqual(calls, [{ route: `GET ${gitBase}`, body: undefined }])
    assert.equal(JSON.stringify(overview).includes(token), false)
    assert.equal(JSON.stringify(overview).includes('server-only-secret'), false)
    assert.equal(JSON.stringify(overview).includes('tokenSecretId'), false)
})

test('gitOverview defaults omitted personalAccessIsPrivate to false', async () => {
    const { request } = await signedIn({
        [`GET ${gitBase}`]: () => Response.json({ hosts: [], accounts: [] }),
    })
    const overview = await request('gitOverview', scope)
    assert.deepEqual(overview, { hosts: [], accounts: [], personalAccessIsPrivate: false })
})

test('device sign-in starts, checks once per call, and connects without automatic browser launches', async () => {
    let browserOpened = false
    const previousOpen = globalThis.open
    globalThis.open = () => {
        browserOpened = true
        return null
    }
    try {
        let polls = 0
        const { request, calls } = await signedIn({
            [`POST ${signInBase}`]: () =>
                Response.json({
                    attemptId: ids.attempt,
                    verificationAddress: 'https://github.com/login/device',
                    userCode: 'ABCD-1234',
                    expiresAt: '2026-12-19T10:15:00Z',
                    intervalSeconds: '5',
                    deviceCode: 'server-only-device-code',
                }),
            [`GET ${oneAttempt}`]: () => {
                polls += 1
                if (polls === 1) {
                    return Response.json({ state: 'waiting', accounts: [], problem: null })
                }
                return Response.json({
                    state: 'done',
                    accounts: [{ id: '42', login: 'acme', kind: 'organization', connected: false, token }],
                    problem: null,
                    deviceCode: 'server-only-device-code',
                })
            },
            [`POST ${accountsBase}`]: () => Response.json(wireAccount(), { status: 201 }),
        })

        const started = await request('startGitSignIn', { ...scope, host: ' github ' })
        assert.deepEqual(started, {
            attemptId: ids.attempt,
            verificationAddress: 'https://github.com/login/device',
            userCode: 'ABCD-1234',
            expiresAt: '2026-12-19T10:15:00Z',
            intervalSeconds: 5,
        })
        assert.equal(browserOpened, false)
        assert.equal(JSON.stringify(started).includes('server-only-device-code'), false)

        const waiting = await request('checkGitSignIn', { ...scope, attemptId: started.attemptId })
        assert.deepEqual(waiting, { state: 'waiting', accounts: [], problem: null })
        assert.equal(polls, 1)

        const done = await request('checkGitSignIn', { ...scope, attemptId: started.attemptId })
        assert.deepEqual(done, {
            state: 'done',
            accounts: [{ id: '42', login: 'acme', kind: 'organization', connected: false }],
            problem: null,
        })
        assert.equal(polls, 2)
        assert.equal(JSON.stringify(done).includes(token), false)

        const connected = await request('connectGitAccount', {
            ...scope,
            attemptId: started.attemptId,
            accountId: '42',
        })
        assert.deepEqual(connected, projectedAccount)
        assert.deepEqual(calls, [
            { route: `POST ${signInBase}`, body: { host: 'github' } },
            { route: `GET ${oneAttempt}`, body: undefined },
            { route: `GET ${oneAttempt}`, body: undefined },
            { route: `POST ${accountsBase}`, body: { attemptId: ids.attempt, accountId: '42', label: null } },
        ])
    } finally {
        globalThis.open = previousOpen
    }
})

test('token check and connect never persist, log, or reflect the token', async () => {
    const storeWrites = []
    const storeMap = new Map()
    const spyStore = {
        get: async (key) => storeMap.get(key) ?? null,
        set: async (key, value) => {
            storeWrites.push({ key, value })
            storeMap.set(key, value)
        },
        remove: async (key) => {
            storeMap.delete(key)
        },
    }
    const logged = []
    const origLog = console.log
    const origWarn = console.warn
    const origError = console.error
    const origDebug = console.debug
    const capture = (...args) => logged.push(args.map(String).join(' '))
    console.log = capture
    console.warn = capture
    console.error = capture
    console.debug = capture
    try {
        const { request, calls } = await signedIn(
            {
                [`POST ${gitBase}/token`]: () =>
                    Response.json({
                        attemptId: ids.attempt,
                        accounts: [{ id: 'token:octo', login: 'octo', kind: 'user', connected: false, token }],
                        token,
                    }),
                [`POST ${accountsBase}`]: () =>
                    Response.json(
                        wireAccount({
                            login: 'octo',
                            kind: 'user',
                            usesPersonalAccess: true,
                            label: 'Work token',
                            isPersonal: true,
                            bots: [],
                        }),
                        { status: 201 },
                    ),
            },
            { mode: 'device', store: spyStore },
        )

        const checked = await request('checkGitToken', { ...scope, host: 'github', token: `  ${token}\n` })
        assert.deepEqual(checked, {
            attemptId: ids.attempt,
            accounts: [{ id: 'token:octo', login: 'octo', kind: 'user', connected: false }],
        })
        const connected = await request('connectGitAccount', {
            ...scope,
            attemptId: checked.attemptId,
            accountId: 'token:octo',
            label: '  Work token  ',
        })
        assert.equal(connected.usesPersonalAccess, true)
        assert.equal(connected.label, 'Work token')
        assert.equal(connected.isPersonal, true)
        assert.deepEqual(calls, [
            { route: `POST ${gitBase}/token`, body: { host: 'github', token } },
            {
                route: `POST ${accountsBase}`,
                body: { attemptId: ids.attempt, accountId: 'token:octo', label: 'Work token' },
            },
        ])
        assert.equal(JSON.stringify([checked, connected]).includes(token), false)
        assert.equal(JSON.stringify(storeWrites).includes(token), false)
        assert.equal(logged.join('\n').includes(token), false)
        assert.equal(logged.length, 0)
    } finally {
        console.log = origLog
        console.warn = origWarn
        console.error = origError
        console.debug = origDebug
    }
})

test('setGitAccess normalizes repositories, supports clearing all bots, and disconnect returns undefined', async () => {
    const { request, calls } = await signedIn({
        [`PUT ${oneAccount}/access`]: () => Response.json(wireAccount()),
        [`GET ${oneAccount}/repositories`]: () =>
            Response.json([
                { name: 'private-repo', isPrivate: true, token },
                { name: 'public-repo', isPrivate: false },
            ]),
        [`DELETE ${oneAccount}`]: () => new Response(null, { status: 204 }),
    })

    const updated = await request('setGitAccess', {
        ...scope,
        accountId: ids.account,
        bots: [
            {
                botId: ids.bot,
                access: 'write',
                repositories: [' Website.git ', 'api', 'website', '  ', 'API.GIT'],
            },
            {
                botId: ids.otherBot,
                access: 'read',
                repositories: [],
            },
        ],
    })
    assert.deepEqual(updated, projectedAccount)

    await request('setGitAccess', { ...scope, accountId: ids.account, bots: [] })
    const repos = await request('gitRepositories', { ...scope, accountId: ids.account })
    assert.deepEqual(repos, [
        { name: 'private-repo', isPrivate: true },
        { name: 'public-repo', isPrivate: false },
    ])
    assert.equal(JSON.stringify(repos).includes(token), false)

    assert.equal(await request('disconnectGitAccount', { ...scope, accountId: ids.account }), undefined)
    assert.deepEqual(calls, [
        {
            route: `PUT ${oneAccount}/access`,
            body: {
                bots: [
                    { botId: ids.bot, access: 'write', repositories: ['api', 'website'] },
                    { botId: ids.otherBot, access: 'read', repositories: [] },
                ],
            },
        },
        { route: `PUT ${oneAccount}/access`, body: { bots: [] } },
        { route: `GET ${oneAccount}/repositories`, body: undefined },
        { route: `DELETE ${oneAccount}`, body: undefined },
    ])
})

test('botGitAccess reads a bot summary for space members and strips extra fields', async () => {
    const { request, calls } = await signedIn(
        {
            [`GET ${botGitPath}`]: () =>
                Response.json([
                    {
                        host: 'github',
                        hostName: 'GitHub',
                        login: 'acme',
                        access: 'read',
                        repositories: ['website'],
                        accessToken: token,
                    },
                ]),
        },
        { role: 'member' },
    )
    const list = await request('botGitAccess', { ...scope, bot: ids.bot })
    assert.deepEqual(list, [
        {
            host: 'github',
            hostName: 'GitHub',
            login: 'acme',
            access: 'read',
            repositories: ['website'],
        },
    ])
    assert.equal(JSON.stringify(list).includes(token), false)
    assert.deepEqual(calls, [{ route: `GET ${botGitPath}`, body: undefined }])
})

test('refusals keep status, preserve specific privacy/domain reasons, and never reflect tokens', async () => {
    const privateMessage =
        'That token is private to the person who connected it, so only they can change or disconnect it.'
    const narrowingMessage =
        'A personal access token cannot be narrowed for one bot: a bot given it gets everything the token allows.'
    const rawToken = `  ${token}  `
    const cases = [
        ['gitOverview', 'GET', gitBase, problem(403, 'Forbidden'), 403, /owners and admins/],
        ['startGitSignIn', 'POST', signInBase, problem(400, 'This server has no GitHub app yet.'), 400, /no GitHub app/],
        ['startGitSignIn', 'POST', signInBase, problem(503, 'GitHub could not be reached just now.'), 503, /could not be reached/],
        ['checkGitSignIn', 'GET', oneAttempt, new Response(null, { status: 404 }), 404, /sign-in ended/],
        ['checkGitToken', 'POST', `${gitBase}/token`, problem(400, `Suffix ${token.slice(-6)}`), 400, /^The server refused the request\.$/],
        ['checkGitToken', 'POST', `${gitBase}/token`, problem(400, `Bad token ${token}`), 400, /^The server refused the request\.$/],
        ['checkGitToken', 'POST', `${gitBase}/token`, problem(400, `Echo ${encodeURIComponent(token)}`), 400, /^The server refused the request\.$/],
        ['checkGitToken', 'POST', `${gitBase}/token`, problem(503, 'GitHub could not be reached just now.'), 503, /could not be reached/],
        ['connectGitAccount', 'POST', accountsBase, problem(400, 'acme is already connected.'), 400, /already connected/],
        ['disconnectGitAccount', 'DELETE', oneAccount, problem(403, privateMessage), 403, /private to the person/],
        ['disconnectGitAccount', 'DELETE', oneAccount, problem(403, 'Forbidden'), 403, /owners and admins/],
        ['disconnectGitAccount', 'DELETE', oneAccount, new Response(null, { status: 404 }), 404, /Git account or space/],
        ['setGitAccess', 'PUT', `${oneAccount}/access`, problem(400, narrowingMessage), 400, /cannot be narrowed/],
        ['setGitAccess', 'PUT', `${oneAccount}/access`, problem(403, privateMessage), 403, /private to the person/],
        ['setGitAccess', 'PUT', `${oneAccount}/access`, new Response(null, { status: 404 }), 404, /Git account or space/],
        ['gitRepositories', 'GET', `${oneAccount}/repositories`, problem(403, 'That token is private to the person who connected it.'), 403, /private to the person/],
        ['gitRepositories', 'GET', `${oneAccount}/repositories`, problem(502, 'GitHub refused.'), 502, /GitHub refused/],
        ['gitRepositories', 'GET', `${oneAccount}/repositories`, problem(503, 'The secret vault is unavailable.'), 503, /secret vault/],
        ['botGitAccess', 'GET', botGitPath, new Response(null, { status: 404 }), 404, /bot or space/],
        ['botGitAccess', 'GET', botGitPath, problem(403, 'Forbidden'), 403, /cannot read this bot/],
    ]
    for (const [action, method, path, response, status, pattern] of cases) {
        const { request } = await signedIn({ [`${method} ${path}`]: () => response })
        await assert.rejects(
            request(action, {
                ...scope,
                host: 'github',
                token: rawToken,
                attemptId: ids.attempt,
                accountId: action === 'connectGitAccount' ? '42' : ids.account,
                bot: ids.bot,
                bots: [{ botId: ids.bot, access: 'read', repositories: [] }],
            }),
            (error) => {
                assert.equal(error instanceof ApiError, true, action)
                assert.equal(error.status, status, action)
                assert.match(error.message, pattern, action)
                const serialized = `${error.message}\n${error.stack ?? ''}\n${JSON.stringify(error)}`
                assert.equal(serialized.includes(token), false, action)
                assert.equal(serialized.includes(encodeURIComponent(token)), false, action)
                return true
            },
        )
    }
})

test('a stale-space Git write, sign-in, token check, or repository lookup sends nothing and does not switch back', async () => {
    const other = { ...scope, space: ids.otherSpace }
    const otherOverview = `GET /api/spaces/${ids.otherSpace}/git`
    const { request, calls } = await signedIn({
        [otherOverview]: () => Response.json({ hosts: [], accounts: [], personalAccessIsPrivate: false }),
    })
    await request('gitOverview', other)
    for (const action of gitConnectionSpaceBound) {
        await assert.rejects(
            request(action, {
                ...scope,
                host: 'github',
                token,
                attemptId: ids.attempt,
                accountId: action === 'connectGitAccount' ? '42' : ids.account,
                bots: [],
            }),
            /another space/,
        )
    }
    await assert.rejects(
        request('checkGitToken', { ...other, account: 'someone@example.com', host: 'github', token }),
        /another account/,
    )
    await assert.rejects(request('gitOverview', { space: ids.otherSpace }), /account and a space/)
    await request('gitOverview', other)
    assert.deepEqual(
        calls.map((call) => call.route),
        [otherOverview, otherOverview],
    )
})

test('switching space or signing out mid-flight rejects the stale answer', async () => {
    for (const switchKind of ['space', 'logout']) {
        let release
        const held = new Promise((resolve) => {
            release = resolve
        })
        let reached
        const arrived = new Promise((resolve) => {
            reached = resolve
        })
        const { request } = await signedIn({
            [`POST ${gitBase}/token`]: async () => {
                reached()
                await held
                return Response.json({ attemptId: ids.attempt, accounts: [] })
            },
            [`GET /api/spaces/${ids.otherSpace}/git`]: () =>
                Response.json({ hosts: [], accounts: [], personalAccessIsPrivate: false }),
        })
        const pending = request('checkGitToken', { ...scope, host: 'github', token })
        await arrived
        if (switchKind === 'space') {
            await request('gitOverview', { ...scope, space: ids.otherSpace })
        } else {
            await request('logout')
        }
        release()
        await assert.rejects(pending, { message: 'The session changed. Try again.' })
    }
})

test('no Git action performs automatic retries on 500, 503, or network failure', async () => {
    const scenarios = [
        ['gitOverview', 'GET', gitBase],
        ['startGitSignIn', 'POST', signInBase],
        ['checkGitSignIn', 'GET', oneAttempt],
        ['checkGitToken', 'POST', `${gitBase}/token`],
        ['connectGitAccount', 'POST', accountsBase],
        ['disconnectGitAccount', 'DELETE', oneAccount],
        ['setGitAccess', 'PUT', `${oneAccount}/access`],
        ['gitRepositories', 'GET', `${oneAccount}/repositories`],
        ['botGitAccess', 'GET', botGitPath],
    ]
    for (const [action, method, path] of scenarios) {
        for (const failure of [
            () => problem(503, 'GitHub could not be reached just now.'),
            () => problem(500, 'Internal Server Error'),
            () => {
                throw new TypeError(`Network error sending ${token}`)
            },
        ]) {
            const { request, calls } = await signedIn({ [`${method} ${path}`]: failure })
            await assert.rejects(
                request(action, {
                    ...scope,
                    host: 'github',
                    token,
                    attemptId: ids.attempt,
                    accountId: action === 'connectGitAccount' ? '42' : ids.account,
                    bot: ids.bot,
                    bots: [],
                }),
                (error) => {
                    assert.equal(error instanceof Error, true)
                    assert.equal(`${error.message}\n${error.stack ?? ''}`.includes(token), false)
                    return true
                },
            )
            assert.equal(calls.length, 1, `${action} must not retry automatically`)
        }
    }
})

test('client-side input validation fails closed before any HTTP call and never echoes tokens', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            return { status: 200, value: {} }
        },
    }
    await assert.rejects(handleGitConnections(http, 'startGitSignIn', { host: '  ' }), GitConnectionProblem)
    await assert.rejects(handleGitConnections(http, 'startGitSignIn', { host: 'git hub' }), GitConnectionProblem)
    await assert.rejects(handleGitConnections(http, 'checkGitSignIn', { attemptId: 'not-a-uuid' }), GitConnectionProblem)
    await assert.rejects(handleGitConnections(http, 'checkGitToken', { host: 'github', token: '   ' }), GitConnectionProblem)
    const badSpaceToken = `ghp_${crypto.randomUUID()} bad`
    await assert.rejects(
        handleGitConnections(http, 'checkGitToken', { host: 'github', token: badSpaceToken }),
        (error) => {
            assert.equal(error instanceof GitConnectionProblem, true)
            assert.match(error.message, /no spaces or line breaks/)
            assert.equal(error.message.includes(badSpaceToken), false)
            return true
        },
    )
    const longToken = 'a'.repeat(256)
    await assert.rejects(
        handleGitConnections(http, 'checkGitToken', { host: 'github', token: longToken }),
        (error) => {
            assert.equal(error instanceof GitConnectionProblem, true)
            assert.match(error.message, /too long/)
            assert.equal(error.message.includes(longToken), false)
            return true
        },
    )
    await assert.rejects(
        handleGitConnections(http, 'connectGitAccount', { attemptId: ids.attempt, accountId: ' ' }),
        GitConnectionProblem,
    )
    await assert.rejects(
        handleGitConnections(http, 'connectGitAccount', {
            attemptId: ids.attempt,
            accountId: '42',
            label: 'x'.repeat(61),
        }),
        GitConnectionProblem,
    )
    await assert.rejects(
        handleGitConnections(http, 'connectGitAccount', {
            attemptId: ids.attempt,
            accountId: '42',
            label: 'line1\nline2',
        }),
        GitConnectionProblem,
    )
    await assert.rejects(
        handleGitConnections(http, 'disconnectGitAccount', { account: ids.account }),
        GitConnectionProblem,
    )
    await assert.rejects(
        handleGitConnections(http, 'gitRepositories', { accountId: '00000000-0000-0000-0000-000000000000' }),
        GitConnectionProblem,
    )
    await assert.rejects(
        handleGitConnections(http, 'setGitAccess', { accountId: ids.account }),
        GitConnectionProblem,
    )
    await assert.rejects(
        handleGitConnections(http, 'setGitAccess', {
            accountId: ids.account,
            bots: [
                { botId: ids.bot, access: 'read', repositories: [] },
                { botId: ids.bot.toUpperCase(), access: 'write', repositories: [] },
            ],
        }),
        /only once/,
    )
    await assert.rejects(
        handleGitConnections(http, 'setGitAccess', {
            accountId: ids.account,
            bots: [{ botId: ids.bot, access: 'admin', repositories: [] }],
        }),
        /read or write/,
    )
    await assert.rejects(
        handleGitConnections(http, 'setGitAccess', {
            accountId: ids.account,
            bots: [{ botId: ids.bot, access: 'read', repositories: ['owner/repo'] }],
        }),
        /without the owner/,
    )
    await assert.rejects(
        handleGitConnections(http, 'setGitAccess', {
            accountId: ids.account,
            bots: [{ botId: ids.bot, access: 'read', repositories: ['.git'] }],
        }),
        /not a repository name/,
    )
    await assert.rejects(
        handleGitConnections(http, 'setGitAccess', {
            accountId: ids.account,
            bots: [
                {
                    botId: ids.bot,
                    access: 'read',
                    repositories: Array.from({ length: 101 }, (_, i) => `repo-${i}`),
                },
            ],
        }),
        /at most 100/,
    )
    await assert.rejects(handleGitConnections(http, 'botGitAccess', {}), GitConnectionProblem)
    await assert.rejects(handleGitConnections(http, 'unknownGitAction', {}), /no HTTP mapping/)
    assert.deepEqual(calls, [])
})

test('unreadable responses and unsafe URLs fail closed', async () => {
    const cases = [
        ['gitOverview', {}, { hosts: [hostSummary({ installAddress: 'javascript:alert(1)' })], accounts: [] }],
        ['gitOverview', {}, { hosts: [hostSummary({ installAddress: 'http://github.com/apps/x' })], accounts: [] }],
        ['gitOverview', {}, { hosts: [], accounts: [], personalAccessIsPrivate: 'yes' }],
        [
            'startGitSignIn',
            { host: 'github' },
            {
                attemptId: ids.attempt,
                verificationAddress: 'https://user:pass@github.com/login/device',
                userCode: 'ABCD',
                expiresAt: '2026-12-19T10:15:00Z',
                intervalSeconds: 5,
            },
        ],
        [
            'startGitSignIn',
            { host: 'github' },
            {
                attemptId: ids.attempt,
                verificationAddress: 'https://github.com/login/device',
                userCode: 'ABCD',
                expiresAt: '2026-12-19T10:15:00Z',
                intervalSeconds: 0,
            },
        ],
        ['checkGitSignIn', { attemptId: ids.attempt }, { state: 'slow_down', accounts: [], problem: null }],
        ['checkGitToken', { host: 'github', token }, { attemptId: 'not-a-uuid', accounts: [] }],
        [
            'connectGitAccount',
            { attemptId: ids.attempt, accountId: '42' },
            wireAccount({ kind: 'enterprise' }),
        ],
        [
            'setGitAccess',
            { accountId: ids.account, bots: [] },
            wireAccount({ bots: [{ botId: ids.bot, botName: 'Builder', access: 'admin', repositories: [] }] }),
        ],
        ['gitRepositories', { accountId: ids.account }, [{ name: 'repo', isPrivate: 'yes' }]],
        [
            'botGitAccess',
            { bot: ids.bot },
            [{ host: 'github', hostName: 'GitHub', login: 'acme', access: 'owner', repositories: [] }],
        ],
    ]
    for (const [action, args, payload] of cases) {
        const http = {
            spaceId: ids.space,
            async request() {
                return { status: 200, value: payload }
            },
        }
        await assert.rejects(handleGitConnections(http, action, args), GitConnectionProblem, action)
    }
})
