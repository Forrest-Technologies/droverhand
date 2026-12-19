import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    RuleProblem,
    bodyFromRule,
    inheritedRuleProblem,
    ownRule,
    readBotRule,
    readBotRuleOptions,
    readBotRules,
    readSentenceReading,
    readTryRulesResult,
    ruleBodyOf,
    sentenceLineProblem,
    sentenceOf,
    spaceRuleForBot,
    spaceRuleToggleProblem,
    tryRequestOf,
} from '../src/botRules.ts'
import { botRuleActions, handleBotRules } from '../src/botRulesHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    parent: '12121212-1212-4121-8121-121212121212',
    own: '22222222-2222-4222-8222-222222222222',
    ancestor: '33333333-3333-4333-8333-333333333333',
    spaceRule: '44444444-4444-4444-8444-444444444444',
    locked: '55555555-5555-4555-8555-555555555555',
    missing: '66666666-6666-4666-8666-666666666666',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function condition(overrides = {}) {
    return { kind: 'tool_kind', toolKinds: ['write', 'critical'], ...overrides }
}

function rule(overrides = {}) {
    return {
        id: ids.own,
        botId: ids.bot,
        botName: 'Scout',
        inherited: false,
        name: 'Ask before writes',
        enabled: true,
        position: 0,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [condition()],
        notes: [],
        allBots: false,
        locked: false,
        offHere: false,
        offFor: [ids.parent],
        ...overrides,
    }
}

function listed() {
    return [
        rule({
            id: ids.spaceRule,
            botId: null,
            botName: '',
            inherited: true,
            name: 'Hold card numbers',
            checkpoint: 'before_reply',
            effect: 'redact',
            conditions: [{ kind: 'text_holds', builtin: 'card_number' }],
            allBots: true,
            position: 0,
        }),
        rule({
            id: ids.locked,
            botId: null,
            botName: '',
            inherited: true,
            name: 'Stop leaked keys',
            checkpoint: 'after_tool',
            effect: 'stop',
            conditions: [{ kind: 'text_holds', builtin: 'key' }],
            allBots: true,
            locked: true,
            position: 1,
        }),
        rule({
            id: ids.ancestor,
            botId: ids.parent,
            botName: 'Marshal',
            inherited: true,
            name: 'Ask before mail',
            conditions: [{ kind: 'tool_is', tools: ['mail.send'] }],
            position: 0,
        }),
        rule(),
    ]
}

function options(overrides = {}) {
    return { writtenPatterns: false, sentenceRules: 'available', ...overrides }
}

function draft(overrides = {}) {
    return {
        name: 'Always ask me before sending an email.',
        enabled: true,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [
            {
                kind: 'judged',
                statement: 'Always ask me before sending an email.',
                minConfidence: 0.8,
            },
            { kind: 'tool_kind', toolKinds: ['write', 'critical'] },
        ],
        ...overrides,
    }
}

function trial(overrides = {}) {
    return {
        effect: 'ask',
        ruleId: ids.own,
        ruleName: 'Ask before writes',
        why: 'A write tool needs a person.',
        redactedText: null,
        redactedJson: null,
        applied: ['Ask before writes'],
        catchesCommonForms: false,
        judgment: null,
        probability: null,
        ...overrides,
    }
}

function ownerSession(role = 'owner') {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
        ],
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(fetchImpl, extras = {}) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: fetchImpl,
        ...extras,
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return request
}

function client(respond) {
    const calls = []
    return {
        calls,
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return respond({ method, path, body, calls })
        },
    }
}

test('rule projections keep inherited order and drop the space-wide off-for list', () => {
    const rules = readBotRules(listed())
    assert.equal(rules[0].allBots, true)
    assert.equal(rules[0].inherited, true)
    assert.equal(rules[2].botName, 'Marshal')
    assert.equal(rules[3].id, ids.own)
    assert.equal('offFor' in rules[0], false)
    assert.equal(readBotRuleOptions(options()).sentenceRules, 'available')
    assert.equal(readSentenceReading({ draft: draft(), note: 'The reading could not be made.' }).note, 'The reading could not be made.')
    assert.equal(readTryRulesResult(trial({ judgment: 'unsure', probability: '0.62' })).probability, 0.62)
    assert.equal(sentenceOf({ sentence: '  Always ask me before sending an email.  ' }), 'Always ask me before sending an email.')
    assert.throws(() => sentenceOf({ sentence: 'Ask first.\nThen send.' }), (error) => error instanceof RuleProblem && error.message === sentenceLineProblem)
    assert.throws(() => sentenceOf({ sentence: 'Ask\u0007 first.' }), /one line of up to 200/)
    assert.throws(() => ruleBodyOf({ name: 'Ask', enabled: true, checkpoint: 'whenever', effect: 'ask', conditions: [] }), /when the rule is checked/)
    assert.throws(
        () => ruleBodyOf({ name: 'Ask', enabled: true, checkpoint: 'before_tool', effect: 'ask', conditions: [{ kind: 'judged', minConfidence: 0.4 }] }),
        /50 to 99/,
    )
    assert.equal(tryRequestOf({ checkpoint: 'before_tool', tool: 'mail.send', json: '{}', draft: draft() }).draft.effect, 'ask')
    assert.throws(() => ownRule(rules, ids.ancestor), (error) => error instanceof RuleProblem && error.message === inheritedRuleProblem)
    assert.throws(() => spaceRuleForBot(rules, ids.locked), (error) => error instanceof RuleProblem && error.message === spaceRuleToggleProblem)
    assert.equal(bodyFromRule(rules[3], false).enabled, false)
})

test('handlers list, draft, try, create, edit, enable, delete, and opt out on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && method === 'GET') {
            return { status: 200, value: listed() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/options` && method === 'GET') {
            return { status: 200, value: options() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && method === 'POST') {
            assert.equal(body.name, 'Ask before writes')
            return { status: 201, value: rule() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}` && method === 'PUT') {
            return { status: 200, value: rule({ enabled: body.enabled, name: body.name }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}` && method === 'DELETE') {
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/read-sentence` && method === 'POST') {
            assert.deepEqual(body, { sentence: 'Always ask me before sending an email.' })
            return { status: 200, value: { draft: draft(), note: null } }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/try` && method === 'POST') {
            assert.equal(body.checkpoint, 'before_tool')
            assert.equal(body.draft.effect, 'ask')
            return { status: 200, value: trial() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/space-rules/${ids.spaceRule}` && method === 'PUT') {
            assert.deepEqual(body, { on: false })
            return { status: 200, value: listed()[0] }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const scope = { bot: ids.bot }
    const rules = await handleBotRules(http, 'rules', scope)
    assert.equal(rules.length, 4)
    assert.equal((await handleBotRules(http, 'ruleOptions', scope)).writtenPatterns, false)
    const created = await handleBotRules(http, 'createRule', {
        ...scope,
        name: 'Ask before writes',
        enabled: true,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [condition()],
    })
    assert.equal(created.id, ids.own)
    const updated = await handleBotRules(http, 'updateRule', {
        ...scope,
        rule: ids.own,
        name: 'Ask before writes',
        enabled: true,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [condition()],
    })
    assert.equal(updated.name, 'Ask before writes')
    const disabled = await handleBotRules(http, 'enableRule', { ...scope, rule: ids.own, enabled: false })
    assert.equal(disabled.enabled, false)
    assert.equal(await handleBotRules(http, 'removeRule', { ...scope, rule: ids.own }), undefined)
    const reading = await handleBotRules(http, 'readRuleSentence', {
        ...scope,
        sentence: 'Always ask me before sending an email.',
    })
    assert.equal(reading.draft.checkpoint, 'before_tool')
    const tried = await handleBotRules(http, 'tryRules', {
        ...scope,
        checkpoint: 'before_tool',
        tool: 'mail.send',
        json: '{"to":"a@example.com"}',
        text: null,
        draft: draft(),
    })
    assert.equal(tried.effect, 'ask')
    const opted = await handleBotRules(http, 'setSpaceRuleForBot', { ...scope, rule: ids.spaceRule, on: false })
    assert.equal(opted.allBots, true)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/rules`,
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/rules/options`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/rules`,
            `PUT /api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}`,
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/rules`,
            `PUT /api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}`,
            `DELETE /api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/rules/read-sentence`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/rules/try`,
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/rules`,
            `PUT /api/spaces/${ids.space}/bots/${ids.bot}/space-rules/${ids.spaceRule}`,
        ],
    )
})

test('the transport maps bot rule actions through the chosen space', async () => {
    for (const action of botRuleActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && init.method === 'GET') {
            return Response.json(listed())
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/options`) return Response.json(options())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && init.method === 'POST') {
            return Response.json(rule(), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}` && init.method === 'PUT') {
            return Response.json(rule({ enabled: JSON.parse(init.body).enabled }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}` && init.method === 'DELETE') {
            return new Response(null, { status: 204 })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/read-sentence`) {
            return Response.json({ draft: draft(), note: null })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/try`) {
            return Response.json(trial({ catchesCommonForms: true }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/space-rules/${ids.spaceRule}`) {
            return Response.json({ ...listed()[0], offHere: true })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const rules = await request('rules', scope)
    assert.equal(rules[0].name, 'Hold card numbers')
    assert.equal((await request('ruleOptions', scope)).sentenceRules, 'available')
    const created = await request('createRule', {
        ...scope,
        name: 'Ask before writes',
        enabled: true,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [condition()],
    })
    assert.equal(created.id, ids.own)
    const saved = await request('updateRule', {
        ...scope,
        rule: ids.own,
        name: 'Ask before writes',
        enabled: true,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [condition()],
    })
    assert.equal(saved.enabled, true)
    assert.equal((await request('enableRule', { ...scope, rule: ids.own, enabled: false })).enabled, false)
    assert.equal(await request('removeRule', { ...scope, rule: ids.own }), undefined)
    assert.equal((await request('readRuleSentence', { ...scope, sentence: 'Always ask me before sending an email.' })).draft.effect, 'ask')
    assert.equal((await request('tryRules', { ...scope, checkpoint: 'before_reply', text: 'Here is a card.' })).catchesCommonForms, true)
    assert.equal((await request('setSpaceRuleForBot', { ...scope, rule: ids.spaceRule, on: false })).offHere, true)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('the transport maps the editor nested rule body and dry-run', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const draft = {
        name: 'Ask before writes',
        enabled: true,
        checkpoint: 'before_tool',
        effect: 'ask',
        conditions: [condition()],
    }
    const bodies = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && init.method === 'POST') {
            bodies.push(JSON.parse(init.body))
            return Response.json(rule(), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}` && init.method === 'PUT') {
            bodies.push(JSON.parse(init.body))
            return Response.json(rule({ name: JSON.parse(init.body).name, effect: JSON.parse(init.body).effect }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/try`) {
            bodies.push(JSON.parse(init.body))
            return Response.json(trial({ ruleId: null, ruleName: draft.name }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const created = await request('createRule', { ...scope, rule: draft })
    assert.equal(created.id, ids.own)
    const updated = await request('updateRule', {
        ...scope,
        rule: { ...draft, name: 'Ask before writes and deletes' },
        ruleId: ids.own,
    })
    assert.equal(updated.name, 'Ask before writes and deletes')
    const tried = await request('tryRules', {
        ...scope,
        checkpoint: 'before_tool',
        tool: 'sample.write',
        json: '{"sample":"1854"}',
        draft,
    })
    assert.equal(tried.ruleName, 'Ask before writes')
    assert.deepEqual(bodies[0], draft)
    assert.equal(bodies[1].name, 'Ask before writes and deletes')
    assert.equal(bodies[2].checkpoint, 'before_tool')
    assert.equal(bodies[2].tool, 'sample.write')
    assert.equal(bodies[2].json, '{"sample":"1854"}')
    assert.deepEqual(bodies[2].draft, draft)
})

test('inherited edits, locked opt-out, and a missing rule never write', async () => {
    const scope = { bot: ids.bot }
    const writes = []
    const http = client(async ({ method, path }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && method === 'GET') {
            return { status: 200, value: listed() }
        }
        writes.push(`${method} ${path}`)
        return { status: 200, value: rule() }
    })
    await assert.rejects(
        handleBotRules(http, 'enableRule', { ...scope, rule: ids.ancestor, enabled: false }),
        (error) => error instanceof RuleProblem && error.message === inheritedRuleProblem,
    )
    await assert.rejects(
        handleBotRules(http, 'enableRule', { ...scope, rule: ids.missing, enabled: true }),
        (error) => error instanceof RuleProblem && /gone/.test(error.message),
    )
    await assert.rejects(
        handleBotRules(http, 'setSpaceRuleForBot', { ...scope, rule: ids.locked, on: false }),
        (error) => error instanceof RuleProblem && error.message === spaceRuleToggleProblem,
    )
    await assert.rejects(
        handleBotRules(http, 'setSpaceRuleForBot', { ...scope, rule: ids.own, on: false }),
        (error) => error instanceof RuleProblem && error.message === spaceRuleToggleProblem,
    )
    await assert.rejects(handleBotRules(http, 'readRuleSentence', { ...scope, sentence: '' }), /one line of up to 200/)
    assert.equal(writes.length, 0)
})

test('a member refusal stays a 403 and a locked or stale write keeps the server title', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const member = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path.includes('/rules') || path.includes('/space-rules/')) {
            return problem(403, 'Owners and admins of this space change its bots.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(member('rules', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(member('createRule', { ...scope, name: 'Ask', enabled: true, checkpoint: 'before_tool', effect: 'ask', conditions: [] }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        return true
    })
    await assert.rejects(member('tryRules', { ...scope, checkpoint: 'before_tool', text: 'Hello' }), (error) => error instanceof ApiError && error.status === 403)

    const stale = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules` && init.method === 'GET') {
            return Response.json(listed())
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.own}` && init.method === 'PUT') {
            return problem(404, 'That rule is gone.')
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/space-rules/${ids.spaceRule}` && init.method === 'PUT') {
            return problem(400, 'A locked rule cannot be switched off.')
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules/${ids.ancestor}` && init.method === 'PUT') {
            return problem(404, 'That rule is gone.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        stale('enableRule', { ...scope, rule: ids.own, enabled: false }),
        (error) => error instanceof ApiError && error.status === 404 && /gone/.test(error.message),
    )
    await assert.rejects(
        stale('setSpaceRuleForBot', { ...scope, rule: ids.spaceRule, on: false }),
        (error) => error instanceof ApiError && error.status === 400 && /locked/.test(error.message),
    )
    await assert.rejects(
        stale('updateRule', {
            ...scope,
            rule: ids.ancestor,
            name: 'Ask before mail',
            enabled: false,
            checkpoint: 'before_tool',
            effect: 'ask',
            conditions: [{ kind: 'tool_is', tools: ['mail.send'] }],
        }),
        (error) => error instanceof ApiError && error.status === 404,
    )
})

test('tenant switching keeps bot rules inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/rules`) {
            await held
            return Response.json(listed())
        }
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/rules`) {
            return Response.json([rule({ name: 'Other space rule' })])
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('rules', { ...scope, space: 'outside', bot: ids.bot }), /another space/)
    await assert.rejects(request('rules', { ...scope, bot: 'not-a-bot' }), /bot of this space/)
    await assert.rejects(request('enableRule', { ...scope, bot: ids.bot, rule: 'not-a-rule', enabled: true }), /rule of this bot/)
    const pending = request('rules', { ...scope, bot: ids.bot })
    const switched = request('rules', { ...other, bot: ids.bot })
    release()
    await assert.rejects(pending, /session changed/)
    const rules = await switched
    assert.equal(rules[0].name, 'Other space rule')
})

test('unreadable rule answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/rules')) return { status: 200, value: { id: ids.own } }
        if (path.endsWith('/options')) return { status: 200, value: { writtenPatterns: false, sentenceRules: 'maybe' } }
        if (path.endsWith('/try')) return { status: 400, value: { title: 'Write a sample of at most 20,000 characters.' } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleBotRules(http, 'rules', { bot: ids.bot }), RuleProblem)
    await assert.rejects(handleBotRules(http, 'ruleOptions', { bot: ids.bot }), RuleProblem)
    await assert.rejects(handleBotRules(http, 'tryRules', { bot: ids.bot, checkpoint: 'before_tool', text: 'Hello' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        return true
    })
    await assert.rejects(handleBotRules(http, 'definition', { bot: ids.bot }), /no HTTP mapping/)
})

test('changing a space rule after review requires a fresh decision', async () => {
    const http = client(() => ({ status: 200, value: listed() }))
    const reviewed = { ...readBotRules(listed())[0], effect: 'ask' }
    await assert.rejects(handleBotRules(http, 'setSpaceRuleForBot', {
        bot: ids.bot, rule: ids.spaceRule, on: false, reviewed,
    }), /rule changed/)
    assert.deepEqual(http.calls.map(call => call.method), ['GET'])
})
