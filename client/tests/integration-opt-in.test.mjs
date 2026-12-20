import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { databaseSettings, servingSettings, writeKeys } from '../integration/python-server.mjs'
import { sampleFiles } from '../integration/sample-files.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

test('the disposable server smoke stays opt-in and out of npm test', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.integration, 'node integration/run.mjs')
    assert.equal(manifest.scripts.check.includes('integration'), false)
    const smoke = fs.readFileSync(path.join(root, 'integration/run.mjs'), 'utf8')
    assert.match(smoke, /createApiTransport/)
    assert.match(smoke, /drover-1854-/)
    assert.match(smoke, /sample\.1854@example\.test/)
    assert.match(smoke, /createProject/)
    assert.match(smoke, /retryRun/)
    assert.match(smoke, /createRule/)
    assert.match(smoke, /tryRules/)
    assert.match(smoke, /createRoutine/)
    assert.match(smoke, /Europe\/Berlin/)
    assert.match(smoke, /cleanup/)
    assert.match(smoke, /--initialize-database/)
    assert.match(smoke, /--worker/)
    assert.doesNotMatch(smoke, /dotnet|Drover\.Server/)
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
