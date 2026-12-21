import test from 'node:test'
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createDroverClient } from '../src/api.ts'
import { createBrowserEntryTransport } from '../src/browserLiveEntry.ts'
import { ApiError } from '../src/http.ts'
import { builtinThemes } from '../src/palette.ts'
import { memoryStore } from '../src/session.ts'
import { projectSpaceThemes } from '../src/view.ts'

const ids = {
    spaceA: '11111111-1111-4111-8111-111111111111',
    spaceB: '22222222-2222-4222-8222-222222222222',
    unknownSpace: '33333333-3333-4333-8333-333333333333',
    user: '44444444-4444-4444-8444-444444444444',
    otherUser: '55555555-5555-4555-8555-555555555555',
}

const originA = 'https://alpha.drover.example'
const originB = 'https://beta.drover.example'
const password = `pw_${crypto.randomUUID().replaceAll('-', '')}`
const accessTokenA = `acc_a_${crypto.randomUUID().replaceAll('-', '')}`
const refreshTokenA = `ref_a_${crypto.randomUUID().replaceAll('-', '')}`
const accessTokenB = `acc_b_${crypto.randomUUID().replaceAll('-', '')}`
const refreshTokenB = `ref_b_${crypto.randomUUID().replaceAll('-', '')}`

const user = {
    userId: ids.user,
    email: 'owner@example.com',
    displayName: 'Owner',
    spaces: [
        { id: ids.spaceA, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: ids.spaceB, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

const otherUser = {
    userId: ids.otherUser,
    email: 'other@example.com',
    displayName: 'Other',
    spaces: [{ id: ids.spaceA, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'member' }],
}

const scopeA = { account: user.email, space: ids.spaceA }
const scopeB = { account: user.email, space: ids.spaceB }
const themesPathA = `/api/spaces/${ids.spaceA}/themes`
const themesPathB = `/api/spaces/${ids.spaceB}/themes`

function wireTheme(overrides = {}) {
    return {
        id: 'sample-dusk',
        name: 'Sample dusk',
        source: 'Sample helpdesk',
        file: '{"format":1,"id":"sample-dusk","name":"Sample dusk","intent":"Calm contrast."}',
        extraIgnored: 'drop-me',
        ...overrides,
    }
}

function jsonResponse(status, value, type = 'application/json', cookies = []) {
    const headers = new Headers()
    if (type) headers.set('content-type', type)
    for (const cookie of cookies) headers.append('set-cookie', cookie)
    const bodyText = value === undefined ? '' : typeof value === 'string' ? value : JSON.stringify(value)
    return {
        ok: status >= 200 && status < 300,
        status,
        type: 'basic',
        headers: {
            get: (name) => headers.get(name),
            getSetCookie: () => cookies,
        },
        text: async () => bodyText,
    }
}

function problem(status, title) {
    return jsonResponse(status, { title }, 'application/problem+json')
}

function trackingStore() {
    const inner = memoryStore()
    const writes = []
    return {
        writes,
        get: (key) => inner.get(key),
        async set(key, value) {
            writes.push({ key, value })
            return inner.set(key, value)
        },
        remove: (key) => inner.remove(key),
    }
}

async function signedInTransport(
    respond,
    { mode = 'device', pageOrigin = originA, timeoutMs, account = user } = {},
) {
    const calls = []
    const store = trackingStore()
    let activeUser = account
    const request = createApiTransport({
        mode,
        store: mode === 'device' ? store : undefined,
        pageOrigin: mode === 'browser' ? pageOrigin : undefined,
        readAntiforgery: mode === 'browser' ? () => 'browser-xsrf' : undefined,
        timeoutMs,
        fetch: async (url, init) => {
            const parsed = new URL(url)
            if (parsed.pathname === '/api/antiforgery') {
                return jsonResponse(204, '', 'text/plain', ['XSRF-TOKEN=anti; Path=/; Secure'])
            }
            if (parsed.pathname === '/api/sign-in') {
                const payload = init.body ? JSON.parse(init.body) : {}
                activeUser = payload.email === otherUser.email ? otherUser : account
                return jsonResponse(200, activeUser, 'application/json', ['Session=signed; Path=/; Secure'])
            }
            if (parsed.pathname === '/api/native/session') {
                return jsonResponse(200, {
                    accessToken: accessTokenA,
                    refreshToken: refreshTokenA,
                    expiresIn: 600,
                })
            }
            if (parsed.pathname === '/api/sign-out') {
                return jsonResponse(204, '', 'text/plain')
            }
            if (parsed.pathname.endsWith('/bots')) {
                return jsonResponse(200, [])
            }
            calls.push({
                url,
                origin: parsed.origin,
                path: parsed.pathname + parsed.search,
                method: init.method,
                body: init.body,
                redirect: init.redirect,
                credentials: init.credentials,
                authorization: init.headers.get('authorization'),
                cookie: init.headers.get('cookie'),
                antiforgery: init.headers.get('x-xsrf-token'),
            })
            return respond({ url, parsed, path: parsed.pathname, init })
        },
    })
    await request('login', { address: pageOrigin, email: account.email, password })
    store.writes.length = 0
    return { request, calls, store }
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

test('spaceThemes is registered and aligns with OpenAPI v1 ListSpaceThemes and the Python route', () => {
    assert.equal(implementedActions.includes('spaceThemes'), true)
    assert.equal(new Set(implementedActions).size, implementedActions.length)

    const openapi = JSON.parse(
        readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'),
    )
    const op = openapi.paths['/api/spaces/{spaceId}/themes']?.get
    assert.equal(op?.operationId, 'ListSpaceThemes')
    assert.equal(op?.responses?.['200']?.content?.['application/json']?.schema?.type, 'array')
    assert.equal(
        op?.responses?.['200']?.content?.['application/json']?.schema?.items?.$ref,
        '#/components/schemas/SpaceTheme',
    )
    const schema = openapi.components.schemas.SpaceTheme
    assert.deepEqual(schema.required, ['id', 'name', 'source', 'file'])
    for (const field of ['id', 'name', 'source', 'file']) {
        assert.equal(schema.properties[field]?.type, 'string')
    }

    const pythonRoutes = readFileSync(
        new URL('../../backend/drover/extensions/routes.py', import.meta.url),
        'utf8',
    )
    assert.match(pythonRoutes, /APIRouter\(prefix="\/api\/spaces\/\{space_id:uuid\}"\)/)
    assert.match(pythonRoutes, /@router\.get\("\/themes"\)/)
    assert.match(pythonRoutes, /async def themes\(request: Request, space_id: UUID\)/)
    assert.match(pythonRoutes, /await access\(request, space_id, admin=False\)/)
    assert.match(pythonRoutes, /"id": part\.theme\["id"\]/)
    assert.match(pythonRoutes, /"name": part\.theme\["name"\]/)
    assert.match(pythonRoutes, /"source": row\["name"\]/)
    assert.match(pythonRoutes, /"file": json\.dumps\(part\.theme, ensure_ascii=False, separators=\(",", ":"\)\)/)
})

test('spaceThemes sends contract v1 GET requests in device and browser modes for owners and members', async () => {
    for (const mode of ['device', 'browser']) {
        const { request, calls, store } = await signedInTransport(
            async ({ path }) => {
                if (path === themesPathA) {
                    return jsonResponse(200, [
                        wireTheme(),
                        wireTheme({
                            id: 'night-ledger',
                            name: 'Night ledger',
                            source: 'Ledger pack',
                            file: '{"format":1,"id":"night-ledger"}',
                        }),
                    ])
                }
                if (path === themesPathB) {
                    return jsonResponse(200, [])
                }
                return problem(404, 'Missing')
            },
            { mode },
        )

        const listed = await request('spaceThemes', scopeA)
        assert.deepEqual(listed, [
            {
                id: 'sample-dusk',
                name: 'Sample dusk',
                source: 'Sample helpdesk',
                file: '{"format":1,"id":"sample-dusk","name":"Sample dusk","intent":"Calm contrast."}',
            },
            {
                id: 'night-ledger',
                name: 'Night ledger',
                source: 'Ledger pack',
                file: '{"format":1,"id":"night-ledger"}',
            },
        ])
        assert.equal('extraIgnored' in listed[0], false)

        // Matches account by userId as well as email.
        const byUserId = await request('spaceThemes', { account: user.userId, space: ids.spaceA })
        assert.equal(byUserId.length, 2)

        // Explicitly switch to member space B and verify empty array succeeds for non-admin member.
        await request('bots', scopeB)
        const empty = await request('spaceThemes', scopeB)
        assert.deepEqual(empty, [])

        assert.equal(calls.length, 3)
        assert.equal(calls[0].method, 'GET')
        assert.equal(calls[0].path, themesPathA)
        assert.equal(calls[0].body, undefined)
        assert.equal(calls[0].redirect, 'manual')
        assert.equal(calls[0].antiforgery, null)
        assert.equal(calls[2].method, 'GET')
        assert.equal(calls[2].path, themesPathB)
        assert.equal(calls[2].body, undefined)
        assert.equal(calls[2].redirect, 'manual')
        assert.equal(calls[2].antiforgery, null)

        if (mode === 'device') {
            assert.equal(calls[0].credentials, 'omit')
            assert.equal(calls[0].authorization, `Bearer ${accessTokenA}`)
            assert.equal(calls[0].cookie, null)
            assert.deepEqual(store.writes, [])
        } else {
            assert.equal(calls[0].credentials, 'include')
            assert.equal(calls[0].authorization, null)
            assert.equal(calls[0].cookie, null)
        }
    }
})

test('spaceThemes works through createBrowserEntryTransport on the locked page origin', async () => {
    const seen = []
    const request = createBrowserEntryTransport({
        pageOrigin: originA,
        readCookie: () => 'XSRF-TOKEN=browser-token',
        fetch: async (url, init) => {
            const parsed = new URL(url)
            seen.push({ method: init.method, origin: parsed.origin, path: parsed.pathname, credentials: init.credentials })
            if (parsed.pathname === '/api/antiforgery') return new Response(null, { status: 204 })
            if (parsed.pathname === '/api/sign-in') return Response.json(user)
            if (parsed.pathname === themesPathA) return Response.json([wireTheme()])
            return Response.json({ title: 'Missing' }, { status: 404 })
        },
    })
    await request('login', { address: originA, email: user.email, password })
    const result = await request('spaceThemes', scopeA)
    assert.equal(result.length, 1)
    assert.equal(result[0].id, 'sample-dusk')
    const call = seen.at(-1)
    assert.equal(call.method, 'GET')
    assert.equal(call.origin, originA)
    assert.equal(call.path, themesPathA)
    assert.equal(call.credentials, 'include')
})

test('spaceThemes keeps extension data inert and leaves built-in themes and appearance untouched', async () => {
    const beforeBuiltin = structuredClone(builtinThemes())
    const hostileFile =
        '<style>body{background:url(https://evil.example/x)}</style><script>throw new Error("ran")</script>'
    const { request, calls, store } = await signedInTransport(async ({ path }) => {
        if (path === themesPathA) {
            return jsonResponse(
                200,
                `[{"id":"daybreak","name":"Spoofed","source":"Untrusted pack","file":${JSON.stringify(hostileFile)},"apply":true,"css":"*{}","url":"https://evil.example","__proto__":{"polluted":true}}]`,
            )
        }
        return problem(404, 'Missing')
    })

    const beforeThemesAction = await request('themes')
    const spaceThemes = await request('spaceThemes', scopeA)
    const afterThemesAction = await request('themes')

    assert.deepEqual(spaceThemes, [
        {
            id: 'daybreak',
            name: 'Spoofed',
            source: 'Untrusted pack',
            file: hostileFile,
        },
    ])
    assert.deepEqual(Object.keys(spaceThemes[0]).sort(), ['file', 'id', 'name', 'source'])
    assert.equal(({}).polluted, undefined)
    assert.deepEqual(builtinThemes(), beforeBuiltin)
    assert.deepEqual(afterThemesAction, beforeThemesAction)
    // Only the single GET /themes call occurred; no setAppearance or remote fetch happened.
    assert.equal(calls.length, 1)
    assert.equal(calls[0].method, 'GET')
    assert.equal(calls[0].path, themesPathA)
    assert.deepEqual(store.writes, [])
})

test('projectSpaceThemes and spaceThemes reject malformed wire shapes', async () => {
    assert.deepEqual(projectSpaceThemes([]), [])
    for (const bad of [null, undefined, {}, '[]', 42, true]) {
        assert.throws(() => projectSpaceThemes(bad), /The server’s themes could not be read\./)
    }
    for (const badItem of [
        null,
        [],
        'theme',
        { name: 'N', source: 'S', file: '{}' },
        { id: '', name: 'N', source: 'S', file: '{}' },
        { id: 1, name: 'N', source: 'S', file: '{}' },
        { id: 'a', name: '', source: 'S', file: '{}' },
        { id: 'a', name: 'N', source: '', file: '{}' },
        { id: 'a', name: 'N', source: 'S', file: '' },
        { id: 'a', name: 'N', source: 'S', file: { id: 'a' } },
    ]) {
        assert.throws(() => projectSpaceThemes([badItem]), /The server’s theme could not be read\./)
    }

    const responses = [
        jsonResponse(200, { themes: [] }),
        jsonResponse(200, [wireTheme({ file: null })]),
        jsonResponse(204, '', 'text/plain'),
        jsonResponse(200, 'not-json', 'application/json'),
    ]
    let index = 0
    const { request } = await signedInTransport(async () => responses[index++])
    await assert.rejects(request('spaceThemes', scopeA), /The server’s themes could not be read\./)
    await assert.rejects(request('spaceThemes', scopeA), /The server’s theme could not be read\./)
    await assert.rejects(request('spaceThemes', scopeA), /The server’s themes could not be read\./)
    await assert.rejects(request('spaceThemes', scopeA), /The server’s answer could not be read\./)
})

test('spaceThemes enforces session, account, and active-space scope before hitting the network', async () => {
    // Signed out transport fails closed with zero network calls.
    let unsignedCalls = 0
    const unsigned = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async () => {
            unsignedCalls += 1
            throw new Error('network should not be called')
        },
    })
    await assert.rejects(unsigned('spaceThemes', scopeA), /Sign in before continuing\./)
    await assert.rejects(unsigned('spaceThemes', {}), /Choose an account and a space first\./)
    assert.equal(unsignedCalls, 0)

    // Direct createDroverClient.listSpaceThemes rejects when signed out or before useSpace.
    let clientCalls = 0
    const direct = createDroverClient({
        mode: 'device',
        store: memoryStore(),
        fetch: async (url) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return jsonResponse(204, '', 'text/plain', ['XSRF-TOKEN=a; Path=/'])
            if (path === '/api/sign-in') return jsonResponse(200, user)
            if (path === '/api/native/session') {
                return jsonResponse(200, { accessToken: accessTokenA, refreshToken: refreshTokenA, expiresIn: 600 })
            }
            clientCalls += 1
            return jsonResponse(200, [])
        },
    })
    await assert.rejects(direct.listSpaceThemes(), /Sign in before continuing\./)
    direct.bind(originA)
    await assert.rejects(direct.listSpaceThemes(), /Sign in before continuing\./)
    await direct.signIn(user.email, password)
    await assert.rejects(direct.listSpaceThemes(), /Choose a space first\./)
    assert.equal(clientCalls, 0)

    // Signed-in transport checks account, missing fields, unknown space, and stale-space views.
    const { request, calls } = await signedInTransport(async ({ path }) => {
        if (path === themesPathA) return jsonResponse(200, [wireTheme()])
        return problem(404, 'Missing')
    })

    await assert.rejects(request('spaceThemes', {}), /Choose an account and a space first\./)
    await assert.rejects(request('spaceThemes', { account: user.email }), /Choose an account and a space first\./)
    await assert.rejects(request('spaceThemes', { space: ids.spaceA }), /Choose an account and a space first\./)
    await assert.rejects(
        request('spaceThemes', { account: otherUser.email, space: ids.spaceA }),
        /belongs to another account/,
    )
    await assert.rejects(
        request('spaceThemes', { account: user.email, space: ids.unknownSpace }),
        /belongs to another space/,
    )
    assert.equal(calls.length, 0)

    // Establish active space A.
    const listed = await request('spaceThemes', scopeA)
    assert.equal(listed.length, 1)
    assert.equal(calls.length, 1)

    // Stale space B request must be rejected and must NOT switch active space back to B.
    await assert.rejects(request('spaceThemes', scopeB), /belongs to another space/)
    await assert.rejects(request('spaceThemes', { account: user.email }), /belongs to another space/)
    await assert.rejects(
        request('spaceThemes', { account: otherUser.email, space: ids.spaceA }),
        /belongs to another account/,
    )
    assert.equal(calls.length, 1)

    // Space A is still active and continues working.
    assert.equal((await request('spaceThemes', scopeA)).length, 1)
    assert.equal(calls.length, 2)
})

test('mid-flight space switch, sign-out, account switch, or origin switch discards stale results and stale errors', async () => {
    for (const outcome of ['ok', 'error']) {
        const respond = () => (outcome === 'ok' ? jsonResponse(200, [wireTheme()]) : problem(500, 'Server broke.'))

        // 1. Mid-flight space switch (A -> B)
        {
            let release
            const gate = new Promise((resolve) => {
                release = resolve
            })
            const { request } = await signedInTransport(async () => {
                await gate
                return respond()
            })
            await request('bots', scopeA)
            const pending = request('spaceThemes', scopeA)
            await request('bots', scopeB)
            release()
            await assert.rejects(pending, /The session changed\. Try again\./)
        }

        // 2. Mid-flight round-trip space switch (A -> B -> A) still invalidates by generation
        {
            let release
            const gate = new Promise((resolve) => {
                release = resolve
            })
            const { request } = await signedInTransport(async () => {
                await gate
                return respond()
            })
            await request('bots', scopeA)
            const pending = request('spaceThemes', scopeA)
            await request('bots', scopeB)
            await request('bots', scopeA)
            release()
            await assert.rejects(pending, /The session changed\. Try again\./)
        }

        // 3. Mid-flight sign-out
        {
            let release
            const gate = new Promise((resolve) => {
                release = resolve
            })
            const { request } = await signedInTransport(async () => {
                await gate
                return respond()
            })
            const pending = request('spaceThemes', scopeA)
            await request('logout')
            release()
            await assert.rejects(pending, /The session changed\. Try again\./)
        }

        // 4. Mid-flight account switch on the same origin
        {
            let release
            const gate = new Promise((resolve) => {
                release = resolve
            })
            const { request } = await signedInTransport(async () => {
                await gate
                return respond()
            })
            const pending = request('spaceThemes', scopeA)
            await request('login', { address: originA, email: otherUser.email, password })
            release()
            await assert.rejects(pending, /The session changed\. Try again\./)
        }

        // 5. Mid-flight origin switch via createDroverClient.bind
        {
            let release
            const gate = new Promise((resolve) => {
                release = resolve
            })
            const client = createDroverClient({
                mode: 'device',
                store: memoryStore(),
                fetch: async (url) => {
                    const path = new URL(url).pathname
                    if (path === '/api/antiforgery') {
                        return jsonResponse(204, '', 'text/plain', ['XSRF-TOKEN=anti; Path=/; Secure'])
                    }
                    if (path === '/api/sign-in') return jsonResponse(200, user)
                    if (path === '/api/native/session') {
                        return jsonResponse(200, {
                            accessToken: accessTokenA,
                            refreshToken: refreshTokenA,
                            expiresIn: 600,
                        })
                    }
                    await gate
                    return respond()
                },
            })
            client.bind(originA)
            await client.signIn(user.email, password)
            client.useSpace(user.email, ids.spaceA)
            const pending = client.listSpaceThemes()
            client.bind(originB)
            release()
            await assert.rejects(pending, /The server changed before the request was sent\./)
        }
    }
})

test('a second origin never receives the first origin’s bearer token or cookies on spaceThemes', async () => {
    const serve = async (label, token, refresh) => {
        const seen = []
        const server = await listen(async (req, res) => {
            const url = new URL(req.url, 'http://127.0.0.1')
            for await (const _chunk of req) {
                // drain
            }
            seen.push({ method: req.method, path: url.pathname, headers: req.headers })
            const reply = (code, value, cookies = []) => {
                res.writeHead(code, { 'content-type': 'application/json', 'set-cookie': cookies })
                res.end(value === undefined ? '' : JSON.stringify(value))
            }
            if (url.pathname === '/api/antiforgery') {
                return reply(204, undefined, [`XSRF-TOKEN=${label}-anti; Path=/`])
            }
            if (url.pathname === '/api/sign-in') {
                return reply(200, user, [`Session=${label}-cookie; Path=/`])
            }
            if (url.pathname === '/api/native/session') {
                return reply(200, { accessToken: token, refreshToken: refresh, expiresIn: 600 })
            }
            if (req.headers.authorization !== `Bearer ${token}`) {
                return reply(401, { title: 'Unauthorized' })
            }
            if (url.pathname === themesPathA) {
                return reply(200, [wireTheme({ id: `${label}-theme`, name: `${label} theme`, source: label })])
            }
            return reply(404, { title: 'Not Found' })
        })
        return { ...server, seen }
    }

    const alpha = await serve('alpha', accessTokenA, refreshTokenA)
    const beta = await serve('beta', accessTokenB, refreshTokenB)
    try {
        const request = createApiTransport({ mode: 'device', store: memoryStore() })
        await request('login', { address: alpha.origin, email: user.email, password })
        const alphaThemes = await request('spaceThemes', scopeA)
        assert.equal(alphaThemes[0].id, 'alpha-theme')

        await request('login', { address: beta.origin, email: user.email, password })
        const betaThemes = await request('spaceThemes', scopeA)
        assert.equal(betaThemes[0].id, 'beta-theme')

        assert.equal(
            beta.seen.some((call) => call.headers.authorization === `Bearer ${accessTokenA}`),
            false,
        )
        assert.equal(
            beta.seen.some((call) => JSON.stringify(call.headers.cookie ?? '').includes('alpha-cookie')),
            false,
        )
    } finally {
        await Promise.all([alpha.close(), beta.close()])
    }
})

test('spaceThemes refuses redirects and surfaces HTTP, network, and timeout errors without retrying', async () => {
    for (const [status, title] of [
        [401, 'Sign in again.'],
        [403, 'Forbidden.'],
        [404, 'That space is not available.'],
        [500, 'Server error.'],
        [503, 'Unavailable.'],
    ]) {
        const { request, calls } = await signedInTransport(async () => problem(status, title))
        await assert.rejects(
            request('spaceThemes', scopeA),
            (error) => error instanceof ApiError && error.status === status && error.message === title,
        )
        assert.equal(calls.length, 1)
    }

    // 302 redirect and opaqueredirect are refused without following or retrying.
    for (const redirectResponse of [
        jsonResponse(302, '', 'text/plain'),
        {
            ok: false,
            status: 0,
            type: 'opaqueredirect',
            headers: { get: () => null },
            text: async () => '',
        },
    ]) {
        const { request, calls } = await signedInTransport(async () => redirectResponse)
        await assert.rejects(
            request('spaceThemes', scopeA),
            (error) => error instanceof ApiError && error.status === 0 && /redirected/.test(error.message),
        )
        assert.equal(calls.length, 1)
    }

    // Network failure surfaces clean message with no retry.
    {
        const { request, calls } = await signedInTransport(async () => {
            throw new TypeError('fetch failed')
        })
        await assert.rejects(request('spaceThemes', scopeA), /Couldn’t connect\. Try again\./)
        assert.equal(calls.length, 1)
    }

    // Timeout aborts and surfaces ApiError(0) with no retry.
    {
        const { request, calls } = await signedInTransport(
            async ({ init }) =>
                new Promise((_resolve, reject) => {
                    init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true })
                }),
            { timeoutMs: 25 },
        )
        await assert.rejects(
            request('spaceThemes', scopeA),
            (error) => error instanceof ApiError && error.status === 0 && /ran out of time/.test(error.message),
        )
        assert.equal(calls.length, 1)
    }
})

test('device theme stores only the selection, never crosses spaces or sends it to the server', async () => {
    const { request, calls, store } = await signedInTransport(() => problem(404, 'Unexpected HTTP call.'))
    const choice = { themeId: 'sample-dusk', mode: 'black', accent: 'theme', liveness: 'trail' }
    await request('deviceTheme', { ...scopeA, choice: { ...choice, file: 'discard this field' } })
    assert.deepEqual(await request('deviceTheme', scopeA), choice)
    assert.equal(store.writes.some(write => write.value.includes('discard this field')), false)
    await assert.rejects(request('deviceTheme', { ...scopeA, choice: { ...choice, mode: 'unknown' } }))
    await request('bots', scopeB)
    assert.equal(await request('deviceTheme', scopeB), null)
    for (const action of ['deviceTheme', 'spaceFallbacks', 'saveSpaceFallbacks']) {
        await assert.rejects(request(action, { ...scopeA, choice: null }), /belongs to another space/)
    }
    await request('bots', scopeA)
    assert.deepEqual(await request('deviceTheme', scopeA), choice)
    await request('deviceTheme', { ...scopeA, choice: null })
    assert.equal(await request('deviceTheme', scopeA), null)
    assert.deepEqual(calls, [])
})

test('local reading and bot motion stay separate from account and extension choices', async () => {
    const { request, calls, store } = await signedInTransport(() => problem(404, 'Unexpected HTTP call.'))
    const choice = { themeId: 'sample-dusk', mode: 'black', accent: 'theme', liveness: 'trail' }
    const reading = { readingScale: 2, avatarMotion: false }
    const defaults = { readingScale: 1, avatarMotion: true }
    const here = { ...scopeA, part: 'reading' }
    assert.deepEqual(await request('deviceTheme', here), defaults)
    await request('deviceTheme', { ...scopeA, choice })
    await request('deviceTheme', { ...here, choice: { ...reading, file: 'discard this field' } })
    assert.equal(store.writes.some(write => write.value.includes('discard this field')), false)
    assert.deepEqual(await request('deviceTheme', here), reading)
    assert.deepEqual(await request('deviceTheme', scopeA), choice)
    await request('deviceTheme', { ...scopeA, choice: null })
    assert.deepEqual(await request('deviceTheme', here), reading)
    await request('bots', scopeB)
    assert.deepEqual(await request('deviceTheme', { ...scopeB, part: 'reading' }), defaults)
    await assert.rejects(request('deviceTheme', { ...here, choice: defaults }), /belongs to another space/)
    await request('bots', scopeA)
    assert.deepEqual(await request('deviceTheme', here), reading)
    assert.deepEqual(calls, [])
})
