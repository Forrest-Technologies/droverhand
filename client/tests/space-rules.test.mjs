import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { RuleProblem } from '../src/botRules.ts'
import { handleSpaceRules, readSpaceRule, spaceRuleActions, spaceRuleWrites } from '../src/spaceRulesHandlers.ts'

const ids = {
    rule: '44444444-4444-4444-8444-444444444444',
    first: '11111111-1111-4111-8111-111111111111',
    second: '22222222-2222-4222-8222-222222222222',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}
const base = `/api/spaces/${ids.space}/rules`
const scope = { account: 'owner@example.com', space: ids.space }

function rule(overrides = {}) {
    return {
        id: ids.rule,
        botId: null,
        botName: '',
        inherited: false,
        name: 'Hold card numbers',
        enabled: true,
        position: 1,
        checkpoint: 'before_reply',
        effect: 'redact',
        conditions: [{ kind: 'text_holds', builtin: 'card_number' }],
        notes: [],
        allBots: true,
        locked: true,
        offHere: false,
        offFor: [],
        ...overrides,
    }
}

function edit(reviewed, overrides = {}) {
    const { name, enabled, checkpoint, effect, conditions, locked } = reviewed
    return { name, enabled, checkpoint, effect, conditions, locked, ...overrides }
}

function client(respond) {
    const calls = []
    return {
        calls,
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return respond({ method, path, body })
        },
    }
}

async function signedIn(respond) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: async (url, init) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
                    ],
                })
            }
            return respond(path, init)
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return request
}

test('the transport lists, reads options, creates, changes, and removes on the space paths', async () => {
    for (const action of spaceRuleActions) assert.ok(implementedActions.includes(action))
    assert.deepEqual(spaceRuleWrites, ['createSpaceRule', 'updateSpaceRule', 'removeSpaceRule'])
    const seen = []
    const bodies = []
    const request = await signedIn(async (path, init) => {
        seen.push(`${init.method} ${path}`)
        if (init.body) bodies.push(JSON.parse(init.body))
        if (path === `${base}/options`) return Response.json({ writtenPatterns: true, sentenceRules: 'turned_off' })
        if (path === base && init.method === 'GET') return Response.json([rule({ offFor: [ids.second, ids.first] })])
        if (path === base && init.method === 'POST') return Response.json(rule(), { status: 201 })
        if (path === `${base}/${ids.rule}` && init.method === 'PUT') return Response.json(rule({ enabled: false }))
        if (path === `${base}/${ids.rule}` && init.method === 'DELETE') return new Response(null, { status: 204 })
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const [listed] = await request('spaceRules', scope)
    assert.deepEqual(listed.offFor, [ids.first, ids.second])
    assert.equal((await request('spaceRuleOptions', scope)).sentenceRules, 'turned_off')
    assert.equal((await request('createSpaceRule', { ...scope, rule: edit(listed) })).id, ids.rule)
    const saved = await request('updateSpaceRule', { ...scope, rule: edit(listed, { enabled: false }), reviewed: listed })
    assert.equal(saved.enabled, false)
    assert.equal(await request('removeSpaceRule', { ...scope, reviewed: listed }), undefined)
    assert.deepEqual(seen, [
        `GET ${base}`,
        `GET ${base}/options`,
        `POST ${base}`,
        `GET ${base}`,
        `PUT ${base}/${ids.rule}`,
        `GET ${base}`,
        `DELETE ${base}/${ids.rule}`,
    ])
    assert.deepEqual(bodies[0], edit(listed))
    assert.deepEqual(bodies[1], edit(listed, { enabled: false, position: 1 }))
})

test('a change sends the position asked for and keeps a judged condition', async () => {
    const judged = rule({
        checkpoint: 'before_tool',
        effect: 'ask',
        locked: false,
        conditions: [{ kind: 'judged', statement: 'Ask before sending mail.', minConfidence: 0.8 }],
    })
    const http = client(({ method }) => ({ status: 200, value: method === 'GET' ? [judged] : judged }))
    const reviewed = readSpaceRule(judged)
    await handleSpaceRules(http, 'updateSpaceRule', { reviewed, rule: { ...reviewed, position: 0 } })
    assert.equal(http.calls[1].body.position, 0)
    assert.equal(http.calls[1].body.locked, false)
    assert.deepEqual(http.calls[1].body.conditions, judged.conditions)
    assert.equal('offFor' in http.calls[1].body, false)
})

test('a rule that changed or went away after review is not written', async () => {
    const reviewed = readSpaceRule(rule({ locked: false }))
    for (const current of [
        rule({ locked: false, effect: 'block' }),
        rule({ locked: false, position: 0 }),
        rule({ locked: false, offFor: [ids.first] }),
    ]) {
        const http = client(() => ({ status: 200, value: [current] }))
        for (const action of ['updateSpaceRule', 'removeSpaceRule']) {
            await assert.rejects(
                handleSpaceRules(http, action, { reviewed, rule: edit(reviewed) }),
                (error) => error instanceof ApiError && error.status === 409,
            )
        }
        assert.ok(http.calls.every((call) => call.method === 'GET'))
    }
    const gone = client(() => ({ status: 200, value: [] }))
    await assert.rejects(
        handleSpaceRules(gone, 'removeSpaceRule', { reviewed }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    assert.equal(gone.calls.length, 1)
})

test('a missing review, lock choice, or unreadable answer fails before any write', async () => {
    const http = client(() => ({ status: 200, value: [rule({ botId: ids.first, allBots: false })] }))
    const reviewed = readSpaceRule(rule())
    const { locked, ...unsaid } = edit(reviewed)
    await assert.rejects(handleSpaceRules(http, 'createSpaceRule', { rule: unsaid }), /locked/)
    await assert.rejects(handleSpaceRules(http, 'updateSpaceRule', { reviewed, rule: unsaid }), /locked/)
    await assert.rejects(handleSpaceRules(http, 'createSpaceRule', {}), RuleProblem)
    await assert.rejects(handleSpaceRules(http, 'updateSpaceRule', { rule: edit(reviewed) }), /Reload the rule/)
    await assert.rejects(handleSpaceRules(http, 'removeSpaceRule', {}), /Reload the rule/)
    assert.equal(http.calls.length, 0)
    await assert.rejects(handleSpaceRules(http, 'spaceRules'), RuleProblem)
    await assert.rejects(handleSpaceRules(http, 'removeSpaceRule', { reviewed }), RuleProblem)
    assert.ok(http.calls.every((call) => call.method === 'GET'))
    await assert.rejects(handleSpaceRules(http, 'rules'), /no HTTP mapping/)
})

test('refusals keep their status and say who may act', async () => {
    const answers = [
        [403, 'Forbidden', /owners and admins/],
        [404, '', /no longer available/],
        [400, 'A bot has at most 50 rules. Remove one first.', /at most 50/],
    ]
    for (const [status, title, expected] of answers) {
        const request = await signedIn(async () => Response.json({ title }, { status }))
        await assert.rejects(
            request('createSpaceRule', { ...scope, rule: edit(rule()) }),
            (error) => error instanceof ApiError && error.status === status && expected.test(error.message),
        )
    }
})

test('a screen left open in another space neither writes nor switches the space back', async () => {
    const seen = []
    let release
    let started
    const held = new Promise((resolve) => {
        release = resolve
    })
    const reading = new Promise((resolve) => {
        started = resolve
    })
    let hold = false
    const request = await signedIn(async (path, init) => {
        seen.push(`${init.method} ${path}`)
        if (path === base && init.method === 'GET' && hold) {
            started()
            await held
        }
        return Response.json(path.startsWith(base) ? [rule()] : [])
    })
    const reviewed = readSpaceRule(rule())
    const args = { ...scope, rule: edit(reviewed), reviewed }
    await request('spaceRules', { ...scope, space: ids.otherSpace })
    seen.length = 0
    for (const action of spaceRuleWrites) await assert.rejects(request(action, args), /another space/)
    assert.deepEqual(seen, [])
    await request('spaceRules', scope)
    hold = true
    seen.length = 0
    const pending = request('updateSpaceRule', args)
    await reading
    const switched = request('spaceRules', { ...scope, space: ids.otherSpace })
    release()
    await assert.rejects(pending, /session changed/)
    await switched
    assert.ok(seen.every((entry) => entry.startsWith('GET ')))
})
