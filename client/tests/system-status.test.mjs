import test from 'node:test'
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createDroverClient } from '../src/api.ts'
import { createBrowserEntryTransport } from '../src/browserLiveEntry.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import {
    SystemStatusProblem,
    readPolicyStatus,
    readStatusReport,
    spaceIdOf,
    statusRowAreas,
    statusRowStates,
    validateStatusTargetArgs,
} from '../src/systemStatus.ts'
import {
    handleSystemStatus,
    systemStatusActions,
    systemStatusSpaceBound,
} from '../src/systemStatusHandlers.ts'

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

const scopeA = { account: user.email, space: ids.spaceA }
const scopeB = { account: user.email, space: ids.spaceB }
const spaceStatusPathA = `/api/spaces/${ids.spaceA}/status`

function wirePolicyStatus(extras = {}) {
    return {
        preset: 'self_hosted',
        rules: [
            {
                rule: 'KeyRingProtection',
                setting: 'FilePermissions',
                isEnforced: true,
                enforcedBy: 'Server start',
                extraIgnored: 'drop-me',
            },
            {
                rule: 'SpaceAdminsSeeServerStatus',
                setting: 'true',
                isEnforced: true,
                enforcedBy: 'GET /api/spaces/{spaceId}/status',
            },
            {
                rule: 'SpaceQuotas',
                setting: 'Unlimited',
                isEnforced: false,
                enforcedBy: 'Later: quotas',
            },
        ],
        extraIgnored: 'drop-me',
        ...extras,
    }
}

function wireStatusReport(extras = {}) {
    return {
        serverRowsShown: true,
        rows: [
            {
                area: 'server',
                name: 'Database',
                state: 'ok',
                summary: 'Row isolation enforced.',
                checkedAt: null,
                extraIgnored: 'drop-me',
            },
            {
                area: 'server',
                name: 'Key ring',
                state: 'ok',
                summary: 'Ticket and vault keys loaded.',
                checkedAt: null,
            },
            {
                area: 'server',
                name: 'Public address',
                state: 'warning',
                summary: 'Check the public HTTPS address.',
                checkedAt: null,
            },
            {
                area: 'server',
                name: 'Scheduler',
                state: 'ok',
                summary: 'Working.',
                checkedAt: '2026-12-20T01:15:30.123456+00:00',
            },
            {
                area: 'server',
                name: 'Notifications',
                state: 'off',
                summary: 'Push delivery is not configured.',
                checkedAt: null,
            },
            {
                area: 'space',
                name: 'Primary',
                state: 'problem',
                summary: 'Did not answer when last checked. Test it again, or replace its key.',
                checkedAt: '2026-12-20T01:10:00.000Z',
            },
        ],
        extraIgnored: 'drop-me',
        ...extras,
    }
}

function jsonResponse(status, value, contentType = 'application/json', cookies = []) {
    const body = value === undefined ? '' : typeof value === 'string' ? value : JSON.stringify(value)
    return {
        ok: status >= 200 && status < 300,
        status,
        type: 'basic',
        headers: {
            get(name) {
                const lower = name.toLowerCase()
                if (lower === 'content-type') return contentType
                if (lower === 'set-cookie') return cookies[0] ?? null
                return null
            },
            getSetCookie() {
                return cookies
            },
        },
        async text() {
            return body
        },
    }
}

function problem(status, title) {
    return jsonResponse(status, { status, title }, 'application/problem+json')
}

function recordingStore() {
    const inner = memoryStore()
    const writes = []
    return {
        writes,
        get: (key) => inner.get(key),
        set: async (key, value) => {
            writes.push([key, value])
            await inner.set(key, value)
        },
        remove: (key) => inner.remove(key),
    }
}

async function signedInTransport(handler, { mode = 'device', pageOrigin = originA, timeoutMs } = {}) {
    const calls = []
    const store = recordingStore()
    const fetch = async (url, init) => {
        const parsed = new URL(url)
        const path = parsed.pathname + parsed.search
        if (path === '/api/antiforgery') {
            return jsonResponse(204, '', 'text/plain', ['XSRF-TOKEN=anti; Path=/; Secure'])
        }
        if (path === '/api/sign-in') {
            return jsonResponse(200, user, 'application/json', ['__Host-Drover.Session=sess; Path=/; Secure'])
        }
        if (path === '/api/native/session') {
            return jsonResponse(200, {
                accessToken: accessTokenA,
                refreshToken: refreshTokenA,
                expiresIn: 600,
            })
        }
        if (path === '/api/sign-out') {
            return jsonResponse(204, '', 'text/plain')
        }
        if (path === `/api/spaces/${ids.spaceA}/bots` || path === `/api/spaces/${ids.spaceB}/bots`) {
            return jsonResponse(200, [])
        }
        calls.push({
            url,
            origin: parsed.origin,
            method: init.method,
            path,
            body: init.body,
            redirect: init.redirect,
            credentials: init.credentials,
            authorization: init.headers.get('authorization'),
            cookie: init.headers.get('cookie'),
            antiforgery: init.headers.get('x-xsrf-token'),
        })
        return handler({ url, origin: parsed.origin, path, init, calls })
    }
    const request =
        mode === 'browser'
            ? createBrowserEntryTransport({
                  pageOrigin,
                  fetch,
                  readAntiforgery: () => 'anti',
              })
            : createApiTransport({ mode: 'device', store, fetch, timeoutMs })
    await request('login', { address: pageOrigin, email: user.email, password })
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

test('system.status actions are registered and align with OpenAPI v1 and Python routes', () => {
    assert.deepEqual([...systemStatusActions], ['policyStatus', 'spaceStatus'])
    assert.deepEqual([...systemStatusSpaceBound], ['spaceStatus'])
    assert.equal(new Set(implementedActions).size, implementedActions.length)
    for (const action of systemStatusActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }

    const openapi = JSON.parse(
        readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'),
    )
    const getStatus = openapi.paths['/api/status']?.get
    assert.equal(getStatus?.operationId, 'GetStatus')
    assert.equal(
        getStatus?.responses?.['200']?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/PolicyStatus',
    )
    assert.deepEqual(openapi.components.schemas.PolicyStatus.required, ['preset', 'rules'])
    assert.deepEqual(openapi.components.schemas.PolicyRuleStatus.required, [
        'rule',
        'setting',
        'isEnforced',
        'enforcedBy',
    ])

    const getSpaceStatus = openapi.paths['/api/spaces/{spaceId}/status']?.get
    assert.equal(getSpaceStatus?.operationId, 'GetSpaceStatus')
    assert.equal(
        getSpaceStatus?.responses?.['200']?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/StatusReport',
    )
    assert.deepEqual(openapi.components.schemas.StatusReport.required, ['serverRowsShown', 'rows'])
    assert.deepEqual(openapi.components.schemas.StatusRow.required, [
        'area',
        'name',
        'state',
        'summary',
        'checkedAt',
    ])

    // Verify Python route wiring and catalogs match the projected shapes.
    const accountRoutes = readFileSync(
        new URL('../../backend/drover/accounts/routes.py', import.meta.url),
        'utf8',
    )
    assert.match(accountRoutes, /@router\.get\("\/status"\)/)
    assert.match(accountRoutes, /await auth\.require\(request\)\s+return policy\.status\(\)/)

    const statusRoutes = readFileSync(
        new URL('../../backend/drover/status.py', import.meta.url),
        'utf8',
    )
    assert.match(statusRoutes, /@router\.get\("\/api\/spaces\/\{space_id:uuid\}\/status"\)/)
    assert.match(statusRoutes, /not in \{"owner", "admin"\}/)
    assert.match(statusRoutes, /return \{"serverRowsShown": server, "rows": rows\}/)

    for (const presetName of ['self_hosted', 'hosted']) {
        const raw = JSON.parse(
            readFileSync(
                new URL(`../../backend/drover/catalog/${presetName}.json`, import.meta.url),
                'utf8',
            ),
        )
        const projected = readPolicyStatus(raw)
        assert.equal(projected.preset, presetName)
        assert.equal(projected.rules.length, raw.rules.length)
        assert.equal(projected.rules.some((r) => r.rule === 'SpaceAdminsSeeServerStatus'), true)
        assert.equal(projected.rules.some((r) => r.rule === 'KeyRingProtection'), true)
    }
})

test('policyStatus and spaceStatus send contract v1 GET requests and project responses in device and browser modes', async () => {
    for (const mode of ['device', 'browser']) {
        const { request, calls, store } = await signedInTransport(
            async ({ path }) => {
                if (path === '/api/status') return jsonResponse(200, wirePolicyStatus())
                if (path === spaceStatusPathA) return jsonResponse(200, wireStatusReport())
                return problem(404, 'Missing')
            },
            { mode },
        )

        // policyStatus works with only account (no space chosen yet) and matches email or userId.
        const policy = await request('policyStatus', { account: user.email, origin: originA })
        assert.deepEqual(policy, {
            preset: 'self_hosted',
            rules: [
                {
                    rule: 'KeyRingProtection',
                    setting: 'FilePermissions',
                    isEnforced: true,
                    enforcedBy: 'Server start',
                },
                {
                    rule: 'SpaceAdminsSeeServerStatus',
                    setting: 'true',
                    isEnforced: true,
                    enforcedBy: 'GET /api/spaces/{spaceId}/status',
                },
                {
                    rule: 'SpaceQuotas',
                    setting: 'Unlimited',
                    isEnforced: false,
                    enforcedBy: 'Later: quotas',
                },
            ],
        })
        assert.equal('extraIgnored' in policy, false)
        assert.equal('extraIgnored' in policy.rules[0], false)

        const policyById = await request('policyStatus', { account: user.userId })
        assert.equal(policyById.preset, 'self_hosted')

        const report = await request('spaceStatus', { ...scopeA, origin: originA })
        assert.equal(report.serverRowsShown, true)
        assert.equal(report.rows.length, 6)
        assert.deepEqual(report.rows[0], {
            area: 'server',
            name: 'Database',
            state: 'ok',
            summary: 'Row isolation enforced.',
            checkedAt: null,
        })
        assert.equal('extraIgnored' in report, false)
        assert.equal('extraIgnored' in report.rows[0], false)
        assert.equal(report.rows[3].checkedAt, '2026-12-20T01:15:30.123456+00:00')
        assert.equal(report.rows[5].area, 'space')
        assert.equal(report.rows[5].state, 'problem')
        assert.equal(report.rows[5].checkedAt, '2026-12-20T01:10:00.000Z')

        assert.equal(calls.length, 3)
        assert.equal(calls[0].method, 'GET')
        assert.equal(calls[0].path, '/api/status')
        assert.equal(calls[0].body, undefined)
        assert.equal(calls[0].redirect, 'manual')
        assert.equal(calls[0].antiforgery, null)
        assert.equal(calls[2].method, 'GET')
        assert.equal(calls[2].path, spaceStatusPathA)
        assert.equal(calls[2].body, undefined)
        assert.equal(calls[2].redirect, 'manual')
        assert.equal(calls[2].antiforgery, null)

        if (mode === 'device') {
            assert.equal(calls[0].credentials, 'omit')
            assert.equal(calls[0].authorization, `Bearer ${accessTokenA}`)
            assert.equal(calls[0].cookie, null)
            assert.equal(calls[2].credentials, 'omit')
            assert.equal(calls[2].authorization, `Bearer ${accessTokenA}`)
            assert.equal(calls[2].cookie, null)
            // Status reads never write to the device secret store.
            assert.deepEqual(store.writes, [])
        } else {
            assert.equal(calls[0].credentials, 'include')
            assert.equal(calls[0].authorization, null)
            assert.equal(calls[2].credentials, 'include')
            assert.equal(calls[2].authorization, null)
        }
    }
})

test('spaceStatus supports hidden server rows (serverRowsShown: false) with space rows or empty rows', async () => {
    const hostedReport = {
        serverRowsShown: false,
        rows: [
            {
                area: 'space',
                name: 'Models',
                state: 'ok',
                summary: 'Answered when last checked.',
                checkedAt: '2026-12-20T01:00:00Z',
            },
        ],
    }
    const { request } = await signedInTransport(async () => jsonResponse(200, hostedReport))
    const result = await request('spaceStatus', scopeA)
    assert.deepEqual(result, hostedReport)

    const empty = await signedInTransport(async () =>
        jsonResponse(200, { serverRowsShown: false, rows: [] }),
    )
    assert.deepEqual(await empty.request('spaceStatus', scopeA), {
        serverRowsShown: false,
        rows: [],
    })
})

test('Search by meaning names its guide only when the server does, and no other address is taken', async () => {
    const summary = 'Search by meaning is off: this database does not have the vector extension.'
    const row = { area: 'server', name: 'Search by meaning', state: 'off', summary, checkedAt: null }
    const read = guide => readStatusReport({ serverRowsShown: true, rows: [{ ...row, ...guide }] }).rows[0]
    assert.deepEqual(read({ guide: 'search-by-meaning' }), { ...row, guide: 'search-by-meaning' })
    assert.deepEqual(read({}), row)
    assert.deepEqual(read({ guide: 'https://example.com' }), row)
})

test('concurrent policyStatus and spaceStatus right after sign-in succeed in either order', async () => {
    for (const order of ['policy-first', 'space-first']) {
        const { request, calls } = await signedInTransport(async ({ path }) => {
            if (path === '/api/status') return jsonResponse(200, wirePolicyStatus())
            if (path === spaceStatusPathA) return jsonResponse(200, wireStatusReport())
            return problem(404, 'Missing')
        })
        const tasks =
            order === 'policy-first'
                ? [request('policyStatus', scopeA), request('spaceStatus', scopeA)]
                : [request('spaceStatus', scopeA), request('policyStatus', scopeA)]
        const results = await Promise.all(tasks)
        assert.equal(results.length, 2)
        assert.equal(calls.length, 2)
    }
})

test('scope enforcement preserves active space and blocks signed-out, wrong-account, unknown-space, and stale-space calls', async () => {
    // Signed-out calls never hit the network.
    let unauthCalls = 0
    const unauth = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async () => {
            unauthCalls += 1
            return jsonResponse(200, wirePolicyStatus())
        },
    })
    await assert.rejects(unauth('policyStatus', { account: user.email }), /Sign in before continuing\./)
    await assert.rejects(unauth('spaceStatus', scopeA), /Sign in before continuing\./)
    assert.equal(unauthCalls, 0)

    const { request, calls } = await signedInTransport(async ({ path }) => {
        if (path === '/api/status') return jsonResponse(200, wirePolicyStatus())
        if (path === spaceStatusPathA) return jsonResponse(200, wireStatusReport())
        return problem(404, 'Missing')
    })

    // Missing or wrong account, unknown space, or invalid space arg never hit the network.
    await assert.rejects(request('policyStatus', {}), /Choose an account first\./)
    await assert.rejects(request('policyStatus', { account: 'other@example.com' }), /another account/)
    await assert.rejects(
        request('policyStatus', { account: user.email, space: ids.unknownSpace }),
        /another space/,
    )
    await assert.rejects(request('policyStatus', { account: user.email, space: '' }), /account and a space/)
    await assert.rejects(request('spaceStatus', { account: user.email }), /account and a space/)
    await assert.rejects(
        request('spaceStatus', { account: 'other@example.com', space: ids.spaceA }),
        /another account/,
    )
    await assert.rejects(
        request('spaceStatus', { account: user.email, space: ids.unknownSpace }),
        /another space/,
    )
    assert.equal(calls.length, 0)

    // policyStatus without space does not bind spaceA, so spaceA can be bound cleanly after.
    await request('policyStatus', { account: user.email })
    assert.equal(calls.length, 1)

    // Bind active space to spaceA.
    await request('spaceStatus', scopeA)
    assert.equal(calls.length, 2)

    // Stale spaceB requests for either action must fail and never switch active space or hit the network.
    await assert.rejects(request('spaceStatus', scopeB), /belongs to another space/)
    await assert.rejects(request('policyStatus', scopeB), /belongs to another space/)
    assert.equal(calls.length, 2)

    // policyStatus without space keeps spaceA active and succeeds.
    await request('policyStatus', { account: user.email })
    assert.equal(calls.length, 3)

    // spaceA is still the active space.
    await request('spaceStatus', scopeA)
    assert.equal(calls.length, 4)
})

test('target overrides and cross-origin arguments fail closed before touching space scope or network', async () => {
    const { request, calls } = await signedInTransport(async ({ path }) => {
        if (path === '/api/status') return jsonResponse(200, wirePolicyStatus())
        if (path === spaceStatusPathA) return jsonResponse(200, wireStatusReport())
        return problem(404, 'Missing')
    })

    for (const action of systemStatusActions) {
        const base = action === 'spaceStatus' ? scopeA : { account: user.email }
        await assert.rejects(
            request(action, { ...base, server: originB }),
            (error) => error instanceof SystemStatusProblem && /signed-in server/.test(error.message),
        )
        await assert.rejects(
            request(action, { ...base, address: originB }),
            (error) => error instanceof SystemStatusProblem && /signed-in server/.test(error.message),
        )
        await assert.rejects(
            request(action, { ...base, origin: originB }),
            /The server changed before the request was sent\./,
        )
        await assert.rejects(
            request(action, { ...base, origin: 'http://alpha.drover.example' }),
            /The server changed before the request was sent\./,
        )
        await assert.rejects(
            request(action, { ...base, origin: 'not a url' }),
            /The server changed before the request was sent\./,
        )
        await assert.rejects(
            request(action, { ...base, origin: 123 }),
            /The server changed before the request was sent\./,
        )
    }
    assert.equal(calls.length, 0)

    // Failed target override on spaceA did not lock active space; spaceB can still be chosen first.
    const { request: fresh } = await signedInTransport(async ({ path }) => {
        if (path === `/api/spaces/${ids.spaceB}/status`) {
            return jsonResponse(200, { serverRowsShown: false, rows: [] })
        }
        return problem(404, 'Missing')
    })
    await assert.rejects(
        fresh('spaceStatus', { ...scopeA, origin: originB }),
        /The server changed before the request was sent\./,
    )
    const spaceBReport = await fresh('spaceStatus', scopeB)
    assert.deepEqual(spaceBReport, { serverRowsShown: false, rows: [] })
})

test('mid-flight space switch, sign-out, or origin switch discards stale or cross-origin status data', async () => {
    // 1. Mid-flight space switch on both actions
    for (const [action, args, payload] of [
        ['policyStatus', scopeA, wirePolicyStatus()],
        ['spaceStatus', scopeA, wireStatusReport()],
    ]) {
        let release
        const gate = new Promise((resolve) => {
            release = resolve
        })
        const { request } = await signedInTransport(async () => {
            await gate
            return jsonResponse(200, payload)
        })
        // Establish spaceA first so bots on spaceB triggers a space switch.
        await request('bots', scopeA)
        const pending = request(action, args)
        await request('bots', scopeB)
        release()
        await assert.rejects(pending, /The session changed\. Try again\./)
    }

    // 2. Mid-flight sign-out on both actions
    for (const [action, args, payload] of [
        ['policyStatus', { account: user.email }, wirePolicyStatus()],
        ['spaceStatus', scopeA, wireStatusReport()],
    ]) {
        let release
        const gate = new Promise((resolve) => {
            release = resolve
        })
        const { request } = await signedInTransport(async () => {
            await gate
            return jsonResponse(200, payload)
        })
        const pending = request(action, args)
        await request('logout')
        release()
        await assert.rejects(pending, /The session changed\. Try again\./)
    }

    // 3. Mid-flight origin switch on both actions via createDroverClient.bind
    for (const [action, args, payload] of [
        ['policyStatus', { account: user.email }, wirePolicyStatus()],
        ['spaceStatus', scopeA, wireStatusReport()],
    ]) {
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
                return jsonResponse(200, payload)
            },
        })
        client.bind(originA)
        await client.signIn(user.email, password)
        const pending = client.systemStatus(action, args)
        client.bind(originB)
        release()
        await assert.rejects(pending, /The server changed before the request was sent\./)
    }
})

test('a second origin never receives the first origin’s bearer token or cookies on status requests', async () => {
    const serve = async (label, token, refresh) => {
        const seen = []
        const server = await listen(async (req, res) => {
            const url = new URL(req.url, 'http://127.0.0.1')
            const chunks = []
            for await (const chunk of req) chunks.push(chunk)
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
            if (url.pathname === '/api/status') {
                return reply(200, wirePolicyStatus({ preset: label === 'alpha' ? 'self_hosted' : 'hosted' }))
            }
            if (url.pathname === spaceStatusPathA) {
                return reply(
                    200,
                    label === 'alpha'
                        ? wireStatusReport()
                        : { serverRowsShown: false, rows: [] },
                )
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
        const alphaPolicy = await request('policyStatus', { account: user.email, origin: alpha.origin })
        const alphaSpace = await request('spaceStatus', { ...scopeA, origin: alpha.origin })
        assert.equal(alphaPolicy.preset, 'self_hosted')
        assert.equal(alphaSpace.serverRowsShown, true)

        // Switch to beta origin.
        await request('login', { address: beta.origin, email: user.email, password })
        // Stale origin guard for alpha fails closed before hitting beta.
        await assert.rejects(
            request('policyStatus', { account: user.email, origin: alpha.origin }),
            /The server changed before the request was sent\./,
        )
        const betaPolicy = await request('policyStatus', { account: user.email, origin: beta.origin })
        const betaSpace = await request('spaceStatus', { ...scopeA, origin: beta.origin })
        assert.equal(betaPolicy.preset, 'hosted')
        assert.equal(betaSpace.serverRowsShown, false)

        // Beta never received alpha's bearer token or cookie.
        assert.equal(
            beta.seen.some((c) => c.headers.authorization === `Bearer ${accessTokenA}`),
            false,
        )
        assert.equal(
            beta.seen.some((c) => String(c.headers.cookie ?? '').includes('alpha-cookie')),
            false,
        )
        // Alpha never received beta's bearer token or cookie.
        assert.equal(
            alpha.seen.some((c) => c.headers.authorization === `Bearer ${accessTokenB}`),
            false,
        )
        assert.equal(
            alpha.seen.some((c) => String(c.headers.cookie ?? '').includes('beta-cookie')),
            false,
        )
    } finally {
        await Promise.all([alpha.close(), beta.close()])
    }
})

test('browser transport locks status requests to page origin and refuses cross-origin login or redirects', async () => {
    const { request } = await signedInTransport(
        async ({ path }) => {
            if (path === '/api/status') return jsonResponse(200, wirePolicyStatus())
            return problem(404, 'Missing')
        },
        { mode: 'browser', pageOrigin: originA },
    )
    await assert.rejects(
        request('login', { address: originB, email: user.email, password }),
        /The browser stays on this server\./,
    )
    await assert.rejects(
        request('policyStatus', { account: user.email, origin: originB }),
        /The server changed before the request was sent\./,
    )
    const policy = await request('policyStatus', { account: user.email, origin: originA })
    assert.equal(policy.preset, 'self_hosted')
})

test('no automatic retries and safe error mapping on HTTP errors, redirects, timeouts, and network failures', async () => {
    const cases = [
        {
            name: '401 generic unauthorized',
            reply: () => problem(401, 'Unauthorized'),
            check: (error) => error instanceof ApiError && error.status === 401 && /Sign in before continuing\./.test(error.message),
        },
        {
            name: '403 generic forbidden',
            reply: () => problem(403, 'Forbidden'),
            check: (error, action) =>
                error instanceof ApiError &&
                error.status === 403 &&
                (action === 'spaceStatus'
                    ? /Only space owners and admins can view status\./.test(error.message)
                    : /cannot view this server’s policy status/.test(error.message)),
        },
        {
            name: '403 specific problem title preserved',
            reply: () => problem(403, 'Space policy blocked this read.'),
            check: (error) =>
                error instanceof ApiError &&
                error.status === 403 &&
                error.message === 'Space policy blocked this read.',
        },
        {
            name: '404 empty body (as Drover Problem(404) sends)',
            reply: () => jsonResponse(404, '', 'text/plain'),
            check: (error, action) =>
                error instanceof ApiError &&
                error.status === 404 &&
                (action === 'spaceStatus'
                    ? /That space is not available\./.test(error.message)
                    : /Server policy status is not available\./.test(error.message)),
        },
        {
            name: '429 rate limited',
            reply: () => problem(429, 'Too many requests.'),
            check: (error) => error instanceof ApiError && error.status === 429 && error.message === 'Too many requests.',
        },
        {
            name: '500 plain-text proxy error never echoed',
            reply: () => jsonResponse(500, `leaked ${accessTokenA} traceback`, 'text/plain'),
            check: (error) =>
                error instanceof ApiError &&
                error.status === 500 &&
                !error.message.includes(accessTokenA) &&
                !error.message.includes('traceback'),
        },
        {
            name: '503 generic service unavailable',
            reply: () => problem(503, 'Service Unavailable'),
            check: (error) =>
                error instanceof ApiError &&
                error.status === 503 &&
                /Server status is temporarily unavailable\./.test(error.message),
        },
        {
            name: '302 redirect refused and not followed',
            reply: () => ({
                ok: false,
                status: 302,
                type: 'basic',
                headers: {
                    get(name) {
                        return name.toLowerCase() === 'location' ? `${originB}/steal` : null
                    },
                },
                async text() {
                    return ''
                },
            }),
            check: (error) => error instanceof ApiError && error.status === 0 && /redirected/.test(error.message),
        },
        {
            name: 'opaqueredirect refused',
            reply: () => ({
                ok: false,
                status: 0,
                type: 'opaqueredirect',
                headers: { get: () => null },
                async text() {
                    return ''
                },
            }),
            check: (error) => error instanceof ApiError && error.status === 0 && /redirected/.test(error.message),
        },
        {
            name: 'network TypeError mapped without retry',
            reply: () => {
                throw new TypeError('fetch failed')
            },
            check: (error) => /Couldn’t connect\. Try again\./.test(error.message),
        },
        {
            name: 'timeout mapped without retry',
            timeoutMs: 25,
            reply: ({ init }) =>
                new Promise((_, reject) => {
                    init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true })
                }),
            check: (error) => error instanceof ApiError && error.status === 0 && /ran out of time/.test(error.message),
        },
    ]

    for (const [action, args] of [
        ['policyStatus', { account: user.email }],
        ['spaceStatus', scopeA],
    ]) {
        for (const item of cases) {
            const { request, calls } = await signedInTransport(item.reply, {
                timeoutMs: item.timeoutMs,
            })
            await assert.rejects(
                request(action, args),
                (error) => {
                    assert.equal(item.check(error, action), true, `${action} / ${item.name}: ${error}`)
                    return true
                },
            )
            assert.equal(calls.length, 1, `no retry on ${action} / ${item.name}`)
            assert.equal(calls[0].redirect, 'manual')
        }
    }
})

test('response projectors fail closed on secret-like fields, hidden server rows, and malformed payloads', async () => {
    const secret = `sec_${crypto.randomUUID().replaceAll('-', '')}`

    const badPolicyPayloads = [
        null,
        [],
        'self_hosted',
        {},
        wirePolicyStatus({ preset: '' }),
        wirePolicyStatus({ preset: 'self_hosted\n' }),
        wirePolicyStatus({ rules: 'nope' }),
        wirePolicyStatus({ apiKey: secret }),
        wirePolicyStatus({ accessToken: secret }),
        wirePolicyStatus({ password: secret }),
        wirePolicyStatus({ cookie: secret }),
        wirePolicyStatus({ bearerToken: secret }),
        wirePolicyStatus({
            rules: [{ rule: 'AllowWebTools', setting: 'true', isEnforced: true, enforcedBy: 'RunExecutor', secret }],
        }),
        wirePolicyStatus({
            rules: [{ rule: 'AllowWebTools', setting: 'true', isEnforced: 'true', enforcedBy: 'RunExecutor' }],
        }),
        wirePolicyStatus({
            rules: [{ rule: '', setting: 'true', isEnforced: true, enforcedBy: 'RunExecutor' }],
        }),
        wirePolicyStatus({
            rules: [{ rule: 'AllowWebTools', setting: '', isEnforced: true, enforcedBy: 'RunExecutor' }],
        }),
        wirePolicyStatus({
            rules: [{ rule: 'AllowWebTools', setting: 'true', isEnforced: true, enforcedBy: '' }],
        }),
        wirePolicyStatus({
            rules: [
                { rule: 'AllowWebTools', setting: 'true', isEnforced: true, enforcedBy: 'RunExecutor' },
                { rule: 'AllowWebTools', setting: 'false', isEnforced: true, enforcedBy: 'RunExecutor' },
            ],
        }),
    ]

    for (const payload of badPolicyPayloads) {
        assert.throws(
            () => readPolicyStatus(payload),
            (error) => error instanceof SystemStatusProblem && !error.message.includes(secret),
        )
    }

    const badReportPayloads = [
        null,
        [],
        'ok',
        {},
        wireStatusReport({ serverRowsShown: 'true' }),
        wireStatusReport({ rows: null }),
        wireStatusReport({ secretValue: secret }),
        wireStatusReport({ authorization: secret }),
        wireStatusReport({ credential: secret }),
        // Server rows must never be returned when serverRowsShown is false.
        {
            serverRowsShown: false,
            rows: [
                {
                    area: 'server',
                    name: 'Database',
                    state: 'ok',
                    summary: 'Row isolation enforced.',
                    checkedAt: null,
                },
            ],
        },
        wireStatusReport({
            rows: [
                {
                    area: 'server',
                    name: 'Key ring',
                    state: 'ok',
                    summary: 'Loaded.',
                    checkedAt: null,
                    vaultKey: secret,
                },
            ],
        }),
        wireStatusReport({
            rows: [{ area: 'global', name: 'Database', state: 'ok', summary: 'Ok.', checkedAt: null }],
        }),
        wireStatusReport({
            rows: [{ area: 'space', name: 'Primary', state: 'healthy', summary: 'Ok.', checkedAt: null }],
        }),
        wireStatusReport({
            rows: [{ area: 'space', name: '', state: 'ok', summary: 'Ok.', checkedAt: null }],
        }),
        wireStatusReport({
            rows: [{ area: 'space', name: 'Primary', state: 'ok', summary: '', checkedAt: null }],
        }),
        // checkedAt is required on StatusRow (must be null or ISO date-time with timezone).
        wireStatusReport({
            rows: [{ area: 'space', name: 'Primary', state: 'ok', summary: 'Ok.' }],
        }),
        wireStatusReport({
            rows: [{ area: 'space', name: 'Primary', state: 'ok', summary: 'Ok.', checkedAt: 'yesterday' }],
        }),
        wireStatusReport({
            rows: [{ area: 'space', name: 'Primary', state: 'ok', summary: 'Ok.', checkedAt: '2026-12-20' }],
        }),
        wireStatusReport({
            rows: [{ area: 'space', name: 'Primary', state: 'ok', summary: 'Ok.', checkedAt: 1700000000 }],
        }),
    ]

    for (const payload of badReportPayloads) {
        assert.throws(
            () => readStatusReport(payload),
            (error) => error instanceof SystemStatusProblem && !error.message.includes(secret),
        )
    }

    // Non-JSON 200 body fails closed via transport without retrying.
    const nonJson = await signedInTransport(async () => jsonResponse(200, '<html>not json</html>', 'text/html'))
    await assert.rejects(nonJson.request('policyStatus', { account: user.email }), /could not be read/)
    assert.equal(nonJson.calls.length, 1)
})

test('direct validators and handler enforce spaceId path safety and reject unknown actions', async () => {
    assert.deepEqual([...statusRowAreas], ['server', 'space'])
    assert.deepEqual([...statusRowStates], ['ok', 'warning', 'problem', 'off'])

    assert.equal(spaceIdOf(ids.spaceA), ids.spaceA)
    assert.throws(() => spaceIdOf(''), /Choose a space first\./)
    assert.throws(() => spaceIdOf(null), /Choose a space first\./)
    for (const bad of ['..', '.', 'a/b', 'a\\b', 'space?x=1', 'space#frag', 'space%2f1', ' space ', 'a\nb', 'a\uD800b']) {
        assert.throws(() => spaceIdOf(bad), SystemStatusProblem, bad)
    }

    assert.doesNotThrow(() => validateStatusTargetArgs({ origin: originA }, originA))
    assert.throws(() => validateStatusTargetArgs({ server: originA }, originA), SystemStatusProblem)
    assert.throws(() => validateStatusTargetArgs({ address: originA }, originA), SystemStatusProblem)
    assert.throws(() => validateStatusTargetArgs({ origin: originB }, originA), /The server changed/)

    let called = 0
    const stubHttp = {
        spaceId: '../status',
        async request() {
            called += 1
            return { status: 200, value: wireStatusReport() }
        },
    }
    await assert.rejects(handleSystemStatus(stubHttp, 'spaceStatus'), SystemStatusProblem)
    await assert.rejects(handleSystemStatus(stubHttp, 'unknownStatusAction'), /no HTTP mapping/)
    assert.equal(called, 0)
})
