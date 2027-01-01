import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { inspect } from 'node:util'
import test from 'node:test'
import fixture from '../../contracts/openapi/private-input.json' with { type: 'json' }
import { createApiTransport } from '../src/actions.ts'
import {
    currentPrivateInput, inputProblem, latestInputCall, openInput, readPrivateCard, requestsInput,
} from '../src/privateInput.ts'
import { runStatusName } from '../src/runActivity.ts'
import { memoryStore } from '../src/session.ts'

const { card, submissionBeforeAddingToken: submission, receipt } = fixture
const call = card.requestId
const thread = randomUUID()
const space = randomUUID()
const other = randomUUID()
const account = 'sample@example.test'
const target = { account, thread, space, call }
const root = '/api/spaces/' + space + '/threads/' + thread + '/private-inputs'
const detail = root + '/' + call

async function client(reply, address = 'https://sample.example.test', mode = 'browser') {
    const request = createApiTransport({
        mode,
        store: mode === 'device' ? memoryStore() : undefined,
        readAntiforgery: () => randomUUID(),
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/native/session') return Response.json({
                accessToken: randomUUID(), refreshToken: randomUUID(), expiresIn: 600,
            })
            if (path === '/api/sign-in') return Response.json({
                userId: randomUUID(), email: account, displayName: 'Sample owner',
                spaces: [space, other].map(id => ({ id, name: 'Sample', slug: id, kind: 'team', role: 'owner' })),
            })
            return reply(path, init)
        },
    })
    await request('login', { address, email: account, password: randomUUID() })
    return request
}

test('the shared transport keeps private writes separate from approval, chat and ordinary answers', async () => {
    const githubToken = randomUUID()
    const calls = []
    const request = await client((path, init) => {
        calls.push([path, init.method, init.redirect, init.headers.has('X-XSRF-TOKEN')])
        if (path === root) return Response.json([call])
        if (path === detail) return Response.json({ ...card, githubToken })
        if (path === detail + '/submit') {
            const data = JSON.parse(init.body)
            assert.ok(data.githubToken === githubToken)
            delete data.githubToken
            assert.deepEqual(data, submission)
            return Response.json({ ...receipt, githubToken })
        }
        assert.equal(init.body, undefined)
        return Response.json({ status: path.endsWith('decline') ? 'declined' : 'revoked', expiresAt: null })
    })
    assert.deepEqual(await request('privateInputs', target), [call])
    const read = await request('privateInput', target)
    assert.equal(read.token && read.answer, true)
    assert.ok(!inspect(read).includes(githubToken))
    assert.deepEqual(await request('submitPrivateInput', { ...target, ...submission, githubToken, text: 'extra' }), receipt)
    for (const action of ['declinePrivateInput', 'revokePrivateInput']) await request(action, { ...target, githubToken })
    assert.deepEqual(calls, [
        [root, 'GET', 'manual', false], [detail, 'GET', 'manual', false],
        ...['submit', 'decline', 'revoke'].map(path => [detail + '/' + path, 'POST', 'manual', true]),
    ])
    for (const extra of [{ space: other }, { account: 'another@example.test' }, { call: '../send' },
        { thread: '../send' }, { shareAnswer: false }, { ttlMinutes: 2 }]) {
        await assert.rejects(request('submitPrivateInput', { ...target, ...submission, githubToken, ...extra }))
    }
    assert.equal(calls.length, 5)
})

test('device submissions use bearer auth and send only the selected fields', async () => {
    const githubToken = randomUUID()
    const { confirmation, ttlMinutes, answer } = submission
    const payloads = [{ confirmation, ttlMinutes, githubToken }, { confirmation, ttlMinutes, answer, shareAnswer: true }]
    let writes = 0
    const request = await client((path, init) => {
        assert.equal(path, detail + '/submit')
        assert.ok(init.headers.get('Authorization')?.startsWith('Bearer '))
        assert.ok(!init.headers.has('Cookie') && !init.headers.has('X-XSRF-TOKEN'))
        const data = JSON.parse(init.body)
        const expected = payloads[writes++]
        assert.ok(data.githubToken === expected.githubToken)
        assert.deepEqual(Object.keys(data).sort(), Object.keys(expected).sort())
        return Response.json(receipt)
    }, undefined, 'device')
    for (const payload of payloads)
        assert.deepEqual(await request('submitPrivateInput', { ...target, ...payload }), receipt)
    assert.equal(writes, 2)
})

test('private input requires HTTPS even on a loopback session', async () => {
    let hits = 0
    const request = await client(() => { hits++ }, 'http://127.0.0.1')
    await assert.rejects(request('submitPrivateInput', { ...target, ...submission, githubToken: randomUUID() }), /HTTPS/)
    assert.equal(hits, 0)
})

test('private errors, ambiguous responses and access refusals never expose input or replay writes', async () => {
    const githubToken = randomUUID()
    for (const status of [0, 200, 400, 401, 403, 404, 409, 413, 429, 503]) {
        let hits = 0
        const request = await client(() => {
            hits++
            if (!status) throw new Error(githubToken)
            return Response.json({ title: githubToken, refusal: githubToken, githubToken }, { status })
        })
        await assert.rejects(request('submitPrivateInput', { ...target, ...submission, githubToken }), error =>
            !inspect(error).includes(githubToken) && !error.conflict && !error.refusal)
        if (status === 403 || status === 404) {
            await assert.rejects(request('privateInput', target), error => error.status === status)
            assert.equal(hits, 2)
        } else assert.equal(hits, 1)
    }
})

test('registered fields, consent, verified destination, expiry and request identity are bound', () => {
    const mixed = readPrivateCard(card, call)
    const githubToken = randomUUID()
    const values = { githubToken, answer: 'Release' }
    assert.equal(inputProblem(mixed, values, true), '')
    assert.ok(inputProblem(mixed, values, false))
    assert.ok(inputProblem(mixed, { ...values, answer: ' ' }, true))
    assert.ok(inputProblem(mixed, { ...values, answer: 'x'.repeat(1001) }, true))
    assert.ok(inputProblem(mixed, { ...values, answer: 'copy ' + githubToken }, true))
    assert.ok(inputProblem(mixed, { ...values, githubToken: ' ' }, true))
    const [answer, token] = card.fields
    assert.equal(inputProblem(readPrivateCard({ ...card, fields: [token] }, call), { githubToken }, false), '')
    const ordinary = readPrivateCard({ ...card, fields: [answer], operation: 'Share an answer',
        destination: "This conversation's agent" }, call)
    assert.equal(inputProblem(ordinary, { answer: 'Release' }, true), '')
    for (const change of [{ requestId: randomUUID() }, { fields: [] }, { fields: [token, token] },
        { fields: [{ ...token, sharedWithAgent: true }] }, { fields: [{ ...answer, type: 'secret' }] },
        { fields: [{ ...token, name: 'additional' }] }, { ttlMinutes: [1, 120] }, { expiresAt: null },
        { operation: 'Different action' }, { destination: 'https://sample.example.test' }]) {
        assert.throws(() => readPrivateCard({ ...card, ...change }, call))
    }
    assert.ok(requestsInput(fixture.tool) && requestsInput('conversation.request_input'))
    assert.equal(runStatusName('waiting', 'awaiting_input'), 'Waiting for private input')
})

test('receipts and unknown states cannot resurrect a field', () => {
    for (const status of ['submitted', 'consuming', 'used', 'declined', 'revoked', 'expired', 'cancelled',
        'unavailable', 'unexpected', '__proto__']) {
        const result = readPrivateCard({ ...card, status }, call)
        assert.ok(!result.token && !result.answer)
        assert.equal(openInput(result.status), status === 'submitted' || status === 'consuming')
    }
})

test('a second approved request wins over prior approvals, excluding helper and undecided calls', () => {
    const first = { toolCallId: call, toolName: fixture.tool, state: 'approved' }
    const second = { ...first, toolCallId: other, toolName: 'conversation.request_input' }
    const tools = [first, second, { ...first, helperId: randomUUID() }, { ...first, state: 'awaiting_approval' }]
    assert.equal(latestInputCall(tools), other)
    assert.equal(latestInputCall([first, { ...second, state: 'running' }]), other)
    assert.equal(latestInputCall([{ ...first, state: 'completed' }]), undefined)
})

test('a terminal approval resolves the active request for the same run and host, or keeps its receipt', async () => {
    const { botId, runId } = card
    const closed = { ...card, status: 'used', expiresAt: null }
    const next = { ...card, requestId: other }
    const wrongRun = randomUUID(), wrongBot = randomUUID()
    const cards = new Map([[call, closed], [other, next], [wrongRun, { ...card, runId: randomUUID() }],
        [wrongBot, { ...card, botId: randomUUID() }]])
    const reads = []
    let ids = [call, wrongRun, wrongBot, other]
    const request = async (action, args) => {
        assert.equal(args.thread, thread)
        reads.push(args.call ?? action)
        return action === 'privateInputs' ? ids : cards.get(args.call)
    }
    const resolve = (id, waiting = true) =>
        currentPrivateInput(request, thread, botId, runId, id, waiting, () => true)
    assert.equal(await resolve(call), next)
    assert.deepEqual(reads.splice(0), [call, 'privateInputs', wrongRun, wrongBot, other])
    assert.equal(await resolve(other), next)
    assert.equal(await resolve(call, false), closed)
    assert.deepEqual(reads.splice(0), [other, call])
    ids = [wrongRun, wrongBot]
    assert.equal(await resolve(call), closed)
    assert.equal(await resolve(undefined), undefined)
})
