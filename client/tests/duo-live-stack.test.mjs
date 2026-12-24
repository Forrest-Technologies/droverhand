import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
    sampleAltModelId,
    sampleAltReply,
    sampleModelId,
    sampleReply,
    startDuoSampleModel,
} from '../integration/duo-model.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const host = fs.readFileSync(path.join(root, 'integration/duo-host.mjs'), 'utf8')
const model = fs.readFileSync(path.join(root, 'integration/duo-model.mjs'), 'utf8')
const readme = fs.readFileSync(path.join(root, 'integration/duo-README.md'), 'utf8')

test('the Duo live simulator stack stays opt-in and out of npm test', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.duo, 'node integration/duo-host.mjs')
    assert.equal(manifest.scripts.check.includes('duo'), false)
    assert.equal(manifest.scripts.check.includes('integration'), false)
    assert.match(readme, /not part of `npm test`/)
    assert.match(readme, /does not launch a simulator or a device/)
    assert.doesNotMatch(readme, /dotnet|Drover\.Server|\.NET/)
})

test('the Duo host bootstraps the Python server, generates credentials, binds loopback, and refuses production ports', () => {
    assert.match(host, /python-server\.mjs/)
    assert.match(host, /databaseSettings/)
    assert.match(host, /servingSettings/)
    assert.match(host, /writeKeys/)
    assert.match(host, /postgresImage/)
    assert.match(host, /--initialize-database/)
    assert.match(host, /--worker/)
    assert.match(host, /createApiTransport/)
    assert.match(host, /randomBytes/)
    assert.match(host, /Sample-1854-duo-\$\{secret\(\)\}/)
    assert.match(host, /mode: 0o600/)
    assert.match(host, /127\.0\.0\.1/)
    assert.match(host, /reservedPort = 8080/)
    assert.match(host, /drover-1854-duo-/)
    assert.doesNotMatch(host, /dotnet|Drover\.Server|ASPNETCORE|DataProtection__KeyPath|seedSampleSpace/)
    assert.doesNotMatch(host, /POSTGRES_PASSWORD=\$\{/)
    assert.doesNotMatch(host, /0\.0\.0\.0/)
    assert.doesNotMatch(host, /localhost:8080/)
    assert.doesNotMatch(host, /DROVER_DUO_SERVER_DLL/)
    assert.doesNotMatch(host, /\/Users\/brianlehmann\/Workspace/)
    assert.doesNotMatch(host, /console\.log\([^)]*password/)
    assert.doesNotMatch(host, /console\.log\([^)]*setupCode/)
    assert.doesNotMatch(host, /simctl|idb|adb|Simulator/)
    assert.match(model, /server\.listen\(0, '127\.0\.0\.1'/)
})

test('the Duo host cleans up on startup failure, signals, and unexpected API or worker exit', () => {
    assert.match(host, /SIGINT/)
    assert.match(host, /SIGTERM/)
    assert.match(host, /SERVER_EXIT/)
    assert.match(host, /WORKER_EXIT/)
    assert.match(host, /await cleanup\(\)/)
    assert.match(host, /docker', \['rm', '-f', '-v', container\]/)
    assert.match(host, /fs\.rm\(work, \{ recursive: true, force: true \}/)
    assert.doesNotMatch(host, /SERVER_RESTARTED/)
    assert.doesNotMatch(host, /startServer\(owned\.serverConfig\)/)
})

test('the Duo sample model stays on loopback and distinguishes the alternate reply', async () => {
    const started = await startDuoSampleModel()
    try {
        assert.match(started.origin, /^http:\/\/127\.0\.0\.1:\d+$/)
        assert.equal(started.origin.includes(':8080'), false)
        const listed = await fetch(`${started.baseUrl}/models`)
        assert.equal(listed.ok, true)
        const catalog = await listed.json()
        assert.deepEqual(
            catalog.data.map((item) => item.id),
            [sampleModelId, sampleAltModelId],
        )
        const primary = await fetch(`${started.baseUrl}/chat/completions`, {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ model: sampleModelId, messages: [{ role: 'user', content: 'Sample 1854 duo hello' }] }),
        })
        const primaryBody = await primary.json()
        assert.equal(primaryBody.choices[0].message.content, sampleReply)
        const alternate = await fetch(`${started.baseUrl}/chat/completions`, {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ model: sampleAltModelId, messages: [{ role: 'user', content: 'Sample 1854 duo hello' }] }),
        })
        const alternateBody = await alternate.json()
        assert.equal(alternateBody.choices[0].message.content, sampleAltReply)
    } finally {
        await started.close()
    }
})

test('Duo state excludes identifiers from server responses', () => {
    const write = host.slice(host.indexOf('await fs.writeFile('), host.indexOf('console.log(`READY'))
    assert.match(write, /password: samplePassword/)
    assert.doesNotMatch(write, /seeded|botId|connection|\bspace\b/)
})

test('both sample models keep parser details out of malformed request responses', async () => {
    const { startSampleModel } = await import('../integration/model.mjs')
    for (const start of [startSampleModel, startDuoSampleModel]) {
        const server = await start()
        try {
            const response = await fetch(`${server.baseUrl}/chat/completions`, { method: 'POST', body: 'invalid-json' })
            assert.equal(response.status, 400)
            assert.deepEqual(await response.json(), { error: { message: 'Invalid sample model request.' } })
        } finally {
            await server.close()
        }
    }
})

test('a gallery scene can request a tool in either sample model response format', async () => {
    const call = { index: 0, id: 'sample', type: 'function', function: { name: 'time_now', arguments: '{}' } }
    const server = await startDuoSampleModel(async () => ({ tool_calls: [call] }))
    try {
        const send = stream => fetch(server.baseUrl + '/chat/completions', {
            method: 'POST', body: JSON.stringify({ model: sampleModelId, stream }),
        })
        const { choices } = await (await send(false)).json()
        assert.deepEqual(choices[0].message.tool_calls, [call])
        assert.equal(choices[0].finish_reason, 'tool_calls')

        const stream = await (await send(true)).text()
        const chunks = stream.split('\n').filter(line => line.startsWith('data: {'))
            .flatMap(line => JSON.parse(line.slice(6)).choices)
        assert.deepEqual(chunks.flatMap(chunk => chunk.delta.tool_calls ?? []), [call])
        assert.equal(chunks.at(-1).finish_reason, 'tool_calls')
    } finally {
        await server.close()
    }
})
