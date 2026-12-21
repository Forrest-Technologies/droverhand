import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { inspect } from 'node:util'
import test from 'node:test'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import {
    commandProblem, handleSandboxManagement, powerChoices, sandboxManagementActions,
} from '../src/sandboxManagementHandlers.ts'

const bot = randomUUID()
const secret = randomUUID()
const space = randomUUID()
const other = randomUUID()
const account = 'sample@example.test'
const root = '/api/spaces/' + space
const list = root + '/sandbox-secrets'
const item = list + '/' + secret
const path = root + '/bots/' + bot + '/sandbox'
const status = {
    hasSandbox: true, available: true, desktop: false, desktopOffered: false, state: 'running',
    botWorking: false, lastUsedAt: null, startFailed: false, pausedByPersonAt: null, pauseKeepsProcesses: true,
    terminal: false,
}

async function signedIn(role, respond) {
    const request = createApiTransport({
        mode: 'browser', readAntiforgery: () => randomUUID(),
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json({
                email: account, userId: randomUUID(), displayName: 'Sample',
                spaces: [space, other].map(id => ({ id, name: 'Sample', slug: id, role, kind: 'team' })),
            })
            return respond(path, init)
        },
    })
    await request('login', { address: 'https://sample.example.test', email: account, password: randomUUID() })
    return (action, args) => request(action, { space, account, bot, ...args })
}

test('console is space-bound, checks the session role and permits member metadata only', async () => {
    for (const name of sandboxManagementActions) assert.ok(implementedActions.includes(name))
    const requests = []
    const member = await signedIn('member', (url, init) => {
        requests.push([init.method, url])
        return Response.json([])
    })
    for (const name of sandboxManagementActions) {
        if (name === 'botSecretNames') assert.deepEqual(await member(name), [])
        else await assert.rejects(member(name, { secret }), error => error.status === 403)
    }
    assert.deepEqual(requests, [['GET', path + '/secrets']])
    const owner = await signedIn('owner', () => Response.json(status))
    assert.deepEqual(await owner('sandboxStatus'), status)
    await assert.rejects(owner('rotateSandboxSecret', { space: other, secret, value: randomUUID() }), /another space/)
})

test('status gates power choices and dispatch sends one POST for each explicit action', async () => {
    const sent = []
    const request = await signedIn('admin', (url, init) => {
        sent.push([init.method, url])
        return Response.json(status)
    })
    for (const change of [{ available: false }, { hasSandbox: false }, { state: 'starting' },
        { state: 'replacing' }, { state: 'unknown' }]) assert.deepEqual(powerChoices({ ...status, ...change }), [])
    assert.deepEqual(powerChoices({ ...status, state: 'none' }), ['rebuild'])
    assert.deepEqual(powerChoices({ ...status, state: 'paused' }), ['resume', 'restart', 'rebuild', 'turn-off'])
    assert.deepEqual(powerChoices(status), ['pause', 'restart', 'rebuild', 'turn-off'])
    const powers = ['pause', 'resume', 'restart', 'rebuild', 'turn-off']
    for (const power of powers) assert.deepEqual(await request('sandboxPower', { power }), status)
    for (const power of ['constructor', '../commands', 'input']) await assert.rejects(request('sandboxPower', { power }))
    assert.deepEqual(sent, powers.map(power => ['POST', path + '/' + power]))
})

test('commands preserve shell whitespace, timeout and partial output and never retry an uncertain result', async () => {
    const command = 'pwd\n\t'
    const result = { exitStatus: null, timedOut: true, stdout: 'sample', stderr: '', newSandbox: true, truncated: true }
    const sent = []
    const request = await signedIn('owner', (url, init) => {
        sent.push([url, init.method, JSON.parse(init.body)])
        return sent.length === 1 ? Response.json(result) : Response.json({}, { status: 503 })
    })
    assert.equal(commandProblem('a'.repeat(4000)), undefined)
    for (const bad of [' ', '\u0000', '\u001b', 'a'.repeat(4001)]) await assert.rejects(request('sandboxCommand', { command: bad }))
    assert.deepEqual(await request('sandboxCommand', { command }), result)
    await assert.rejects(request('sandboxCommand', { command }))
    assert.deepEqual(sent, Array(2).fill([path + '/commands', 'POST', { command }]))
})

test('write-only values are omitted from replies, conflict details, error messages and metadata', async () => {
    const value = randomUUID()
    const metadata = { name: 'SAMPLE', description: '', mode: 'brokered', hosts: ['maps.example.test'], scope: 'bots' }
    const args = { ...metadata, value, botIds: [bot], secret, bot }
    let writes = 0
    const http = {
        spaceId: space,
        async request(method, url, body) {
            if (method === 'GET') {
                if (url === list) return { status: 200, value: [{
                    ...metadata, id: secret, value, bots: [{ id: bot, name: 'Sample', value }],
                    allowInBody: false, allowInQuery: false, createdAt: new Date().toISOString(),
                }] }
                if (url === item + '/history') return { status: 200, value: [{ action: 'created', at: '', value }] }
                return { status: 200, value: [{ ...metadata, from: 'bot', value }] }
            }
            writes++
            assert.ok(body.value === value)
            if (method === 'POST') {
                assert.equal(url, list)
                assert.deepEqual(Object.keys(body).sort(), [
                    'allowInBody', 'allowInQuery', 'botIds', 'confirmRawMode', 'description', 'hosts', 'mode', 'name', 'scope', 'value',
                ])
                return { status: 201, value: { value } }
            }
            assert.equal(url, item + '/value')
            assert.deepEqual(Object.keys(body), ['value'])
            throw new ApiError(409, value, value, { value })
        },
    }
    const run = action => handleSandboxManagement(http, 'owner', action, args)
    assert.equal(await run('createSandboxSecret'), undefined)
    for (const action of ['sandboxSecrets', 'sandboxSecretHistory', 'botSecretNames']) {
        assert.ok(!inspect(await run(action), { depth: null }).includes(value))
    }
    await assert.rejects(run('rotateSandboxSecret'), error =>
        error.status === 409 && !inspect(error, { depth: null }).includes(value))
    assert.equal(writes, 2)
})

test('scope, delivery, description and deletion send only their own fields and require raw confirmation', async () => {
    const calls = []
    const http = {
        spaceId: space,
        async request(method, url, body) {
            calls.push([method, url, body])
            return { status: method === 'DELETE' ? 204 : 200 }
        },
    }
    const run = (action, args = {}) => handleSandboxManagement(http, 'admin', action, { secret, ...args })
    const projectId = randomUUID()
    await assert.rejects(run('changeSandboxBinding', { mode: 'raw' }))
    await assert.rejects(run('changeSandboxBinding', { mode: 'raw', scope: 'project', confirmRawMode: true }))
    await assert.rejects(run('changeSandboxScope', { scope: 'bots', botIds: [] }))
    await run('changeSandboxBinding', { mode: 'raw', hosts: ['maps.example.test'], confirmRawMode: true })
    await run('changeSandboxScope', { scope: 'project', projectId, botIds: [bot] })
    await run('describeSandboxSecret', { description: 'Sample' })
    await run('deleteSandboxSecret')
    assert.deepEqual(calls, [
        ['PUT', item + '/binding', { mode: 'raw', confirmRawMode: true }],
        ['PUT', item + '/scope', { scope: 'project', projectId, confirmRawMode: false }],
        ['PUT', item + '/description', { description: 'Sample' }],
        ['DELETE', item, undefined],
    ])
})
