import test from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import http from 'node:http'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createBrowserEntryTransport } from '../src/browserLiveEntry.ts'
import { memoryStore, originKey, refreshKey } from '../src/session.ts'

const email = 'ada@example.com'
const password = randomBytes(18).toString('base64url')
const setupCode = randomBytes(6).toString('hex').toUpperCase()
const signed = {
    userId: 'user-1',
    email,
    displayName: 'Ada',
    spaces: [{ id: 'space-a', kind: 'personal', name: 'Ada', slug: 'personal-a', role: 'owner' }],
}
const account = (server) => ({ server, email, displayName: 'Ada', password, setupCode })

/** Follows backend/drover/accounts/routes.py: the token is bound to the browser cookie and to who is signed in. */
async function firstRunServer({ status } = {}) {
    let open = true
    let rotation = 0
    const tokens = new Map()
    const seen = []
    const server = http.createServer(async (req, res) => {
        const chunks = []
        for await (const chunk of req) chunks.push(chunk)
        const payload = chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) : undefined
        const path = new URL(req.url, 'http://127.0.0.1').pathname
        seen.push({ method: req.method, path, headers: req.headers, payload })
        const cookies = Object.fromEntries(
            (req.headers.cookie ?? '').split('; ').filter(Boolean).map((pair) => pair.split('=')),
        )
        const reply = (code, value, set = []) => {
            res.writeHead(code, { 'content-type': 'application/json', 'set-cookie': set })
            res.end(value === undefined ? '' : JSON.stringify(value))
        }
        const antiforgery = (who) => {
            rotation += 1
            tokens.set(`proof-${rotation}`, { browser: `browser-${rotation}`, who })
            return [
                `__Host-Drover.Antiforgery=browser-${rotation}; Path=/; Secure; HttpOnly`,
                `XSRF-TOKEN=proof-${rotation}; Path=/; Secure`,
            ]
        }
        const who = cookies['__Host-Drover.Session'] === 'session-1' ? signed.userId : 'anonymous'
        const proven = () => {
            const proof = tokens.get(req.headers['x-xsrf-token'])
            return proof?.who === who && proof.browser === cookies['__Host-Drover.Antiforgery']
        }
        if (path === '/api/setup' && req.method === 'GET') {
            if (status) return reply(status.code, status.value)
            return open ? reply(200, { requiresCode: true }) : reply(404)
        }
        if (path === '/api/antiforgery') return reply(204, undefined, antiforgery(who))
        if (req.method !== 'GET' && !proven()) return reply(400, { title: 'The antiforgery token is missing or invalid.' })
        if (path === '/api/setup') {
            if (!open) return reply(404)
            if (payload.setupCode !== setupCode) return reply(403, { title: 'The setup code is required.' })
            open = false
            return reply(201, signed, [
                '__Host-Drover.Session=session-1; Path=/; Secure; HttpOnly',
                ...antiforgery(signed.userId),
            ])
        }
        if (path === '/api/native/session') {
            return reply(200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
        }
        if (path === '/api/sign-out') return reply(204)
        return reply(404)
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    return {
        origin: `http://127.0.0.1:${server.address().port}`,
        seen,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function recordingStore() {
    const store = memoryStore()
    const written = []
    return {
        ...store,
        written,
        set: async (key, value) => {
            written.push([key, value])
            await store.set(key, value)
        },
    }
}

function assertNoCredentials(text) {
    assert.equal(text.includes(password), false)
    assert.equal(text.includes(setupCode), false)
}

test('the setup actions are registered', () => {
    for (const action of ['setupStatus', 'createFirstAccount']) assert.ok(implementedActions.includes(action))
})

test('setup status is open, then closed on 404, and neither answer remembers the server', async () => {
    const server = await firstRunServer()
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store })
    try {
        assert.deepEqual(await request('setupStatus', { server: server.origin }), { open: true, requiresCode: true })
        assert.equal(await request('address'), null)
        assert.deepEqual(store.written, [])
        assert.equal(server.seen[0].headers.cookie, undefined)
        await request('createFirstAccount', account(server.origin))
        assert.deepEqual(await request('setupStatus', { server: server.origin }), { open: false, requiresCode: false })
    } finally {
        await server.close()
    }
})

test('setup status failures stay errors', async () => {
    for (const status of [{ code: 500 }, { code: 429 }, { code: 200, value: { open: true } }, { code: 204 }]) {
        const server = await firstRunServer({ status })
        try {
            const request = createApiTransport({ mode: 'device', store: memoryStore() })
            await assert.rejects(request('setupStatus', { server: server.origin }), undefined, String(status.code))
        } finally {
            await server.close()
        }
    }
    const offline = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async () => {
            throw new TypeError('fetch failed')
        },
    })
    await assert.rejects(offline('setupStatus', { server: 'https://drover.example' }), /connect/)
    await assert.rejects(offline('setupStatus', { server: 'http://drover.example' }), /HTTPS/)
    await assert.rejects(offline('setupStatus', {}), /Choose a server/)
})

test('a device creates the first account, exchanges it for native tokens, and keeps no credential', async () => {
    const server = await firstRunServer()
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store })
    try {
        const person = await request('createFirstAccount', account(server.origin))
        assert.deepEqual(person, {
            userId: signed.userId,
            sessionOnly: false,
            account: email,
            displayName: 'Ada',
            spaces: [{ id: 'space-a', name: 'Ada', role: 'owner' }],
        })
        assert.deepEqual(
            server.seen.map((call) => `${call.method} ${call.path}`),
            ['GET /api/antiforgery', 'POST /api/setup', 'POST /api/native/session'],
        )
        const [, created, exchanged] = server.seen
        assert.deepEqual(created.payload, { email, displayName: 'Ada', password, setupCode })
        assert.equal(created.headers.authorization, undefined)
        assert.notEqual(exchanged.headers['x-xsrf-token'], created.headers['x-xsrf-token'])
        assert.deepEqual(store.written, [
            [originKey(), server.origin],
            [refreshKey(server.origin), 'refresh-1'],
        ])
        assertNoCredentials(JSON.stringify([store.written, person]))
        assertNoCredentials(JSON.stringify(server.seen.map(({ path, headers }) => [path, headers])))
    } finally {
        await server.close()
    }
})

test('a browser creates the first account on its own origin and uses the rotated antiforgery token', async () => {
    const server = await firstRunServer()
    const jar = new Map()
    const calls = []
    // Stands in for the browser: it keeps the cookies, and script sends none itself.
    const browserFetch = async (url, init) => {
        const headers = new Headers(init.headers)
        calls.push({ url, credentials: init.credentials, cookie: headers.get('cookie') })
        if (jar.size) headers.set('cookie', [...jar].map(([name, value]) => `${name}=${value}`).join('; '))
        const response = await fetch(url, { ...init, headers })
        for (const cookie of response.headers.getSetCookie()) jar.set(...cookie.split(';')[0].split('='))
        return response
    }
    const request = createBrowserEntryTransport({
        pageOrigin: server.origin,
        fetch: browserFetch,
        readCookie: () => (jar.has('XSRF-TOKEN') ? `XSRF-TOKEN=${jar.get('XSRF-TOKEN')}` : null),
    })
    try {
        await assert.rejects(request('setupStatus', { server: 'https://other.example' }), /stays on this server/)
        await assert.rejects(request('createFirstAccount', account('https://other.example')), /stays on this server/)
        assert.equal(calls.length, 0)
        assert.equal((await request('setupStatus', { server: server.origin })).open, true)
        const person = await request('createFirstAccount', account(server.origin))
        assert.equal(person.account, email)
        assert.equal(person.sessionOnly, false)
        assert.ok(calls.every((call) => call.credentials === 'include' && call.cookie === null))
        assert.equal(server.seen.some((call) => call.path === '/api/native/session'), false)
        await request('logout')
        const out = server.seen.at(-1)
        assert.equal(out.path, '/api/sign-out')
        assert.equal(out.headers['x-xsrf-token'], 'proof-2')
    } finally {
        await server.close()
    }
})

test('a refused setup keeps the status, signs nobody in, and names no credential', async () => {
    const server = await firstRunServer()
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store })
    const refused = (status, title) => (error) => {
        assert.equal(error.status, status)
        assert.match(error.message, title)
        assertNoCredentials(`${error.message}${error.stack}`)
        return true
    }
    try {
        const wrong = { ...account(server.origin), setupCode: null }
        await assert.rejects(request('createFirstAccount', wrong), refused(403, /setup code/))
        assert.equal(server.seen.at(-1).payload.setupCode, null)
        assert.deepEqual(store.written, [])
        await request('createFirstAccount', account(server.origin))
        await request('logout')
        await assert.rejects(request('createFirstAccount', account(server.origin)), refused(404, /404/))
    } finally {
        await server.close()
    }
})

test('missing details are refused before anything is sent', async () => {
    let sent = 0
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async () => {
            sent += 1
            throw new TypeError('not expected')
        },
    })
    const whole = account('https://drover.example')
    for (const name of ['server', 'email', 'displayName', 'password', 'setupCode']) {
        const args = { ...whole }
        delete args[name]
        await assert.rejects(request('createFirstAccount', args), undefined, name)
    }
    assert.equal(sent, 0)
})
