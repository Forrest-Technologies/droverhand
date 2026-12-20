import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createBrowserSession } from '../integration/browser-session.mjs'
import { connectorActions } from '../src/connectorHandlers.ts'
import { startSampleModel } from '../integration/model.mjs'
import { databaseSettings, python, servingSettings, writeKeys } from '../integration/python-server.mjs'
import { sampleFiles } from '../integration/sample-files.mjs'
import { sampleTheme, sampleThemeExtension } from '../integration/sample-theme.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

test('the disposable server smoke stays opt-in and out of npm test', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.integration, 'node integration/run.mjs')
    assert.equal(manifest.scripts.check.includes('integration'), false)
    const smoke = fs.readFileSync(path.join(root, 'integration/run.mjs'), 'utf8')
    assert.match(smoke, /createApiTransport/)
    assert.match(smoke, /createBrowserEntryTransport/)
    assert.match(smoke, /setupStatus/)
    assert.match(smoke, /createFirstAccount/)
    assert.match(smoke, /modelProviderKinds/)
    assert.match(smoke, /createModelConnection/)
    assert.match(smoke, /testModelConnection/)
    assert.match(smoke, /rekeyModelConnection/)
    assert.match(smoke, /removeModelConnection/)
    assert.match(smoke, /fetchCatalog/)
    assert.match(smoke, /spaceModels/)
    assert.match(smoke, /setModelFavorite/)
    assert.match(smoke, /setModelSettings/)
    assert.match(smoke, /clearModelSettings/)
    assert.match(smoke, /setModelVision/)
    assert.match(smoke, /setModelVoice/)
    assert.match(smoke, /StaleModelCatalogSettings/)
    assert.match(smoke, /policyStatus/)
    assert.match(smoke, /spaceStatus/)
    assert.match(smoke, /SystemStatusProblem/)
    assert.match(smoke, /extensions/)
    assert.match(smoke, /previewExtension/)
    assert.match(smoke, /importExtension/)
    assert.match(smoke, /removeExtension/)
    assert.match(smoke, /ExtensionProblem/)
    assert.match(smoke, /spaceThemes/)
    assert.doesNotMatch(smoke, /setAppearance/)
    assert.match(smoke, /drover-1854-/)
    assert.match(smoke, /sample\.1854@example\.test/)
    assert.match(smoke, /createProject/)
    assert.match(smoke, /uploadProjectFile/)
    assert.match(smoke, /downloadProjectFile/)
    assert.match(smoke, /removeProjectFile/)
    assert.match(smoke, /removeProject/)
    assert.match(smoke, /retryRun/)
    assert.match(smoke, /createRule/)
    assert.match(smoke, /tryRules/)
    assert.match(smoke, /createRoutine/)
    assert.match(smoke, /Europe\/Berlin/)
    assert.match(smoke, /cleanup/)
    assert.match(smoke, /--initialize-database/)
    assert.match(smoke, /--worker/)
    assert.doesNotMatch(smoke, /dotnet|Drover\.Server|seedSampleSpace|connectExtension/)
})

test('the sample theme extension holds one theme under an id DroverHand has not taken', () => {
    const server = fs.readFileSync(path.join(root, '../backend/drover/extensions/package.py'), 'utf8')
    const reserved = [...server.match(/_RESERVED = \{([^}]*)\}/)[1].matchAll(/"([a-z-]+)"/g)].map((m) => m[1])
    assert.ok(reserved.length > 0)
    assert.equal([...reserved, 'daybreak'].includes(sampleTheme.id), false)
    assert.match(sampleTheme.id, /^[a-z]+(?:-[a-z]+)*$/)
    assert.ok(Buffer.byteLength(JSON.stringify(sampleTheme)) <= 32 * 1024)
    assert.deepEqual(sampleThemeExtension.contents, [{ kind: 'theme', theme: sampleTheme }])
    assert.equal('settings' in sampleThemeExtension, false)
})

test('the sample file host keeps export bytes in memory', async () => {
    const files = sampleFiles()
    const bytes = new TextEncoder().encode('Sample 1854 export')
    await files.save({ name: 'sample-1854.md', contentType: 'text/markdown', bytes })
    assert.equal(files.saved.length, 1)
    assert.equal(files.saved[0].name, 'sample-1854.md')
    assert.equal(new TextDecoder().decode(files.saved[0].bytes), 'Sample 1854 export')
    assert.equal(await files.pick(), null)
})

test('the sample file host serves queued project picks in order and copies saved bytes', async () => {
    const files = sampleFiles()
    const first = { localId: 'pick-1', name: 'first.bin', size: 2 }
    const second = { localId: 'pick-2', name: 'second.txt', size: 3 }
    files.queuePick(first)
    files.queuePick(second)
    assert.equal(await files.pick({ purpose: 'project' }), first)
    assert.equal(await files.pick({ purpose: 'project', ticket: 7 }), second)
    assert.equal(await files.pick({ purpose: 'project' }), null)
    assert.deepEqual(files.pickRequests, [
        { purpose: 'project' },
        { purpose: 'project', ticket: 7 },
        { purpose: 'project' },
    ])
    const mutable = new Uint8Array([0, 1, 255])
    await files.save({ name: 'exact.bin', contentType: 'application/octet-stream', bytes: mutable })
    mutable[0] = 99
    assert.deepEqual([...files.saved[0].bytes], [0, 1, 255])
})

test('the smoke runs the database image the deployment runs', () => {
    const compose = fs.readFileSync(path.join(root, '../compose.yaml'), 'utf8')
    const image = compose.match(/pgvector\/pgvector:\S+@sha256:[0-9a-f]{64}/)?.[0]
    assert.ok(image)
    assert.ok(fs.readFileSync(path.join(root, 'integration/run.mjs'), 'utf8').includes(image))
})

test('only the initialization step holds the superuser and owner passwords', () => {
    const passwords = { superuser: 'sample-superuser', owner: 'sample-owner', app: 'sample-app' }
    const once = databaseSettings({ port: 1, passwords })
    assert.equal(once.Database__Password, passwords.superuser)
    assert.equal(once.Database__OwnerPassword, passwords.owner)
    const serving = servingSettings({ pgPort: 1, appPassword: passwords.app, serverPort: 2, keys: '/k', files: '/f' })
    assert.equal(serving.Database__AppPassword, passwords.app)
    assert.equal(serving.Database__Host, '127.0.0.1')
    assert.equal(serving.DROVER_BIND, '127.0.0.1')
    const values = Object.values(serving)
    assert.equal(values.includes(passwords.superuser) || values.includes(passwords.owner), false)
})

test('the smoke never passes the caller settings to its processes', () => {
    process.env.DROVER_SAMPLE_1854 = 'sample'
    try {
        const passwords = { superuser: 'a', owner: 'b', app: 'c' }
        const serving = servingSettings({ pgPort: 1, appPassword: 'c', serverPort: 2, keys: '/k', files: '/f' })
        for (const env of [databaseSettings({ port: 1, passwords }), serving]) {
            assert.equal('DROVER_SAMPLE_1854' in env, false)
        }
    } finally {
        delete process.env.DROVER_SAMPLE_1854
    }
})

test('open registration is off unless asked for, and forbids private addresses when it is', () => {
    const settings = { pgPort: 1, appPassword: 'c', serverPort: 2, keys: '/k', files: '/f' }
    const rules = (env) => Object.fromEntries(Object.entries(env).filter(([name]) => name.startsWith('Drover__Policy__')))
    assert.deepEqual(rules(servingSettings(settings)), {})
    assert.deepEqual(rules(servingSettings({ ...settings, openRegistration: true })), {
        Drover__Policy__Rules__OpenRegistration: 'true',
        Drover__Policy__Rules__AllowPrivateAddresses: 'false',
    })
})

test('the second-space phase uses public routes and runs after the first space checks', () => {
    const smoke = fs.readFileSync(path.join(root, 'integration/run.mjs'), 'utf8')
    const helper = fs.readFileSync(path.join(root, 'integration/second-space.mjs'), 'utf8')
    assert.ok(smoke.indexOf('await exerciseSecondSpace(') > smoke.indexOf("'server and worker stayed up'"))
    assert.match(helper, /\/api\/register/)
    assert.match(helper, /createApiTransport/)
    assert.match(helper, /createBrowserEntryTransport/)
    assert.doesNotMatch(helper, /\b(INSERT INTO|UPDATE \w+ SET|DELETE FROM|SELECT .+ FROM)\b|psql|docker|DATABASE_URL/)
})

test('the computers phase simulates an identity only and keeps its secrets in memory', () => {
    const read = (name) => fs.readFileSync(path.join(root, 'integration', name), 'utf8')
    const expiry = read('expire_pairing.py')
    assert.match(expiry, /user=APPLICATION_ROLE/)
    assert.match(expiry, /TenantScope\(pool, TenantContext/)
    assert.doesNotMatch(read('run.mjs'), /psql|UPDATE connectors/)
    const phase = read('connectors.mjs')
    for (const action of connectorActions) assert.match(phase, new RegExp(`'${action}'`))
    const routes = [...phase.matchAll(/asComputer\('([a-z]+)'/g)].map((match) => match[1])
    assert.deepEqual([...new Set(routes)].sort(), ['pair', 'refresh'])
    assert.equal(phase.match(/fetch\(/g).length, 1)
    assert.doesNotMatch(phase, /\/jobs|\/state|console\.|node:fs|node:child_process|writeFile|process\./)
    const smoke = read('run.mjs')
    assert.ok(smoke.indexOf('await exerciseSecondSpace(') < smoke.indexOf('await exerciseConnectors('))
})

test('the smoke generates separate private server keys', async () => {
    const work = fs.mkdtempSync(path.join(os.tmpdir(), 'drover-1854-keys-'))
    try {
        const keys = path.join(work, 'keys')
        await writeKeys(keys)
        const [tickets, vault] = ['tickets', 'vault'].map((name) => {
            const file = path.join(keys, name)
            if (process.platform !== 'win32') assert.equal(fs.statSync(file).mode & 0o077, 0)
            return fs.readFileSync(file, 'utf8').trim()
        })
        assert.equal(Buffer.from(tickets, 'base64url').length, 32)
        assert.equal(Buffer.from(vault, 'base64url').length, 32)
        assert.notEqual(tickets, vault)
    } finally {
        fs.rmSync(work, { recursive: true, force: true })
    }
})

test('the browser smoke session isolates HttpOnly cookies and hides Set-Cookie from script', async () => {
    const origin = 'http://127.0.0.1:49999'
    const sent = []
    const session = createBrowserSession(origin, async (url, init) => {
        sent.push({ url, cookie: new Headers(init.headers).get('cookie') })
        const headers = new Headers({ 'content-type': 'application/json' })
        if (new URL(url).pathname === '/login') {
            headers.append('set-cookie', '__Host-Drover.Session=secret-session; Path=/; Secure; HttpOnly')
            headers.append('set-cookie', 'XSRF-TOKEN=token-1; Path=/; Secure')
        } else if (new URL(url).pathname === '/logout') {
            headers.append('set-cookie', '__Host-Drover.Session=; Path=/; Max-Age=0; Secure; HttpOnly')
        }
        return new Response(JSON.stringify({ ok: true }), { status: 200, headers })
    })

    const loggedIn = await session.fetch(`${origin}/login`, { method: 'POST', credentials: 'include' })
    assert.equal(loggedIn.headers.get('set-cookie'), null)
    assert.deepEqual(loggedIn.headers.getSetCookie(), [])
    assert.equal(session.hasCookie('__Host-Drover.Session'), true)
    assert.equal(session.isHttpOnly('__Host-Drover.Session'), true)
    assert.equal(session.isHttpOnly('XSRF-TOKEN'), false)
    assert.equal(session.readCookie(), 'XSRF-TOKEN=token-1')

    await session.fetch(`${origin}/logout`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'x-xsrf-token': 'token-1' },
    })
    assert.equal(sent[1].cookie, '__Host-Drover.Session=secret-session; XSRF-TOKEN=token-1')
    assert.equal(session.hasCookie('__Host-Drover.Session'), false)
    assert.equal(session.calls[1].hasXsrf, true)
    assert.equal(JSON.stringify(session.calls).includes('token-1'), false)
    assert.equal(JSON.stringify(session.calls).includes('secret-session'), false)
    await assert.rejects(session.fetch('https://other.example/api/setup', { method: 'GET' }), /foreign origin/)
})

test('the sample model checks bearer keys by hash without storing raw secrets', async () => {
    const model = await startSampleModel()
    try {
        const key = 'sample-1854-key-unit-test'
        const res = await fetch(`${model.baseUrl}/models`, {
            headers: { authorization: `Bearer ${key}` },
        })
        assert.equal(res.status, 200)
        assert.equal(model.hasBearerHit(key), true)
        assert.equal(model.hasBearerHit('different-key'), false)
        assert.equal(JSON.stringify(model.hits).includes(key), false)
    } finally {
        await model.close()
    }
})
