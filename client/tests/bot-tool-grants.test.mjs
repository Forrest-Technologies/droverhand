import { accessSummary, connectionGroup, connectionOptions, wholeConnection } from '../src/connectionAssignments.ts'
import { changeSummary, groupOptions, toolGroups } from '../src/toolGroups.ts'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ApiError } from '../src/http.ts'
import { botLevels } from '../src/approvals.ts'
import { botToolGrantActions, handleBotToolGrant } from '../src/botToolGrantHandlers.ts'
import {
    GrantProblem,
    StaleToolReview,
    allowedGrants,
    approvalChoiceOf,
    definitionHashOf,
    grantOf,
    grantProblem,
    readBotTool,
    readBotTools,
    readListedTool,
    refuseGrant,
    refuseReview,
    refuseSpaceLevel,
    spaceLevelProblem,
    toolSearchRows,
} from '../src/botToolGrants.ts'
import { readApprovals } from '../src/botEditor.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    child: '12121212-1212-4121-8121-121212121212',
    builtin: '22222222-2222-4222-8222-222222222222',
    always: '33333333-3333-4333-8333-333333333333',
    connected: '44444444-4444-4444-8444-444444444444',
    missing: '55555555-5555-4555-8555-555555555555',
    connection: '66666666-6666-4666-8666-666666666666',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function tool(overrides = {}) {
    return {
        toolId: ids.builtin,
        name: 'web.search',
        title: 'Search the web',
        description: 'Looks up a public page.',
        source: 'builtin',
        connectionId: null,
        connectionName: null,
        sensitivity: 'read',
        grant: 'ask',
        ceiling: 'allow',
        ceilingBotName: null,
        state: 'available',
        alwaysAsks: false,
        needsReview: false,
        definitionHash: 'hash-1',
        reviewed: { title: 'Old', description: 'Old', inputSchema: { type: 'object' } },
        setup: null,
        ...overrides,
    }
}

function childTools() {
    return [
        tool({
            grant: 'ask',
            ceiling: 'ask',
            ceilingBotName: 'Scout',
        }),
        tool({
            toolId: ids.always,
            name: 'crew.add',
            title: 'Add a bot',
            description: 'Makes a bot beneath this one.',
            sensitivity: 'write',
            grant: 'ask',
            ceiling: 'allow',
            alwaysAsks: true,
        }),
        tool({
            toolId: ids.connected,
            name: 'notes.search',
            title: 'Search notes',
            description: 'Looks in the notes server.',
            source: 'connection',
            connectionId: ids.connection,
            connectionName: 'Notes',
            sensitivity: 'read',
            grant: 'off',
            ceiling: 'allow',
            ceilingBotName: null,
            needsReview: true,
            setup: 'sign_in',
        }),
    ]
}

function approvals(overrides = {}) {
    return { level: 'writes', locked: false, available: ['writes', 'risky', 'never'], inForce: 'writes', ...overrides }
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

test('tool projections keep the Crew shape and drop review snapshots', () => {
    const listed = readBotTools(childTools())
    assert.equal(listed[0].toolId, ids.builtin)
    assert.equal(listed[0].ceiling, 'ask')
    assert.equal(listed[0].ceilingBotName, 'Scout')
    assert.equal('definitionHash' in listed[0], false)
    assert.equal('reviewed' in listed[0], false)
    assert.equal('connectionId' in listed[0], false)
    assert.equal(listed[2].connectionName, 'Notes')
    assert.equal(listed[2].needsReview, true)
    assert.equal(listed[2].setup, 'sign_in')
    assert.deepEqual(allowedGrants(listed[0]), ['off', 'ask'])
    assert.deepEqual(allowedGrants(listed[1]), ['off', 'ask'])
    assert.deepEqual(allowedGrants(listed[2]), ['off', 'ask', 'allow'])
    assert.match(grantProblem(listed[0], 'allow'), /Scout has this tool set to ask/)
    assert.equal(grantProblem(listed[1], 'allow'), 'This tool always needs approval.')
    assert.throws(() => refuseGrant(listed[0], 'allow'), (error) => error instanceof GrantProblem)
    assert.throws(() => grantOf({ grant: 'deny' }), /off, ask, or allow/)
    assert.throws(() => readBotTool(tool({ grant: 'deny' })), /grant/)
})

test('approval narrowing keeps the server floor and refuses a looser space level', () => {
    const policy = readApprovals(approvals({ available: ['writes', 'risky'], inForce: 'writes', locked: true }))
    assert.deepEqual(
        botLevels(policy).map((level) => level.value),
        ['writes'],
    )
    assert.match(spaceLevelProblem(policy, 'never'), /Ask before risky actions/)
    assert.equal(spaceLevelProblem(policy, 'risky'), null)
    assert.throws(() => refuseSpaceLevel(policy, 'never'), (error) => error instanceof GrantProblem)
    assert.deepEqual(approvalChoiceOf({ level: 'risky', locked: true }), { level: 'risky', locked: true })
    assert.throws(() => approvalChoiceOf({ level: 'space', locked: false }), /never ask/)
})

test('tools, grant, and setApprovals use Crew request shapes on v1', async () => {
    for (const action of botToolGrantActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space }
    let tools = childTools()
    let policy = approvals()
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools` && init.method === 'GET') {
            return Response.json(tools)
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools/${ids.connected}` && init.method === 'PUT') {
            const body = JSON.parse(init.body)
            writes.push({ path, body })
            tools = tools.map((item) => (item.toolId === ids.connected ? { ...item, grant: body.grant } : item))
            return Response.json(tools.find((item) => item.toolId === ids.connected))
        }
        if (path === `/api/spaces/${ids.space}/approvals` && init.method === 'GET') return Response.json(policy)
        if (path === `/api/spaces/${ids.space}/approvals` && init.method === 'PUT') {
            const body = JSON.parse(init.body)
            writes.push({ path, body })
            policy = { ...policy, level: body.level, locked: body.locked, inForce: body.level }
            return Response.json(policy)
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })

    const listed = await request('tools', { ...scope, bot: ids.child })
    assert.equal(listed.length, 3)
    assert.equal(listed[0].grant, 'ask')
    assert.equal('reviewed' in listed[0], false)

    const saved = await request('grant', { ...scope, bot: ids.child, tool: ids.connected, grant: 'allow' })
    assert.equal(saved.toolId, ids.connected)
    assert.equal(saved.grant, 'allow')
    assert.equal(saved.connectionName, 'Notes')
    assert.deepEqual(writes[0].body, { grant: 'allow' })

    const next = await request('setApprovals', { ...scope, level: 'risky', locked: true })
    assert.equal(next.level, 'risky')
    assert.equal(next.locked, true)
    assert.equal(next.inForce, 'risky')
    assert.ok(next.levels.some((level) => level.value === 'risky' && level.allowed))
    assert.deepEqual(writes[1].body, { level: 'risky', locked: true })
})

test('a grant above the parent ceiling or always-asks allow never reaches PUT', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.child }
    const puts = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools` && init.method === 'GET') {
            return Response.json(childTools())
        }
        if (init.method === 'PUT') {
            puts.push(path)
            return Response.json(tool())
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        request('grant', { ...scope, tool: ids.builtin, grant: 'allow' }),
        (error) => error instanceof GrantProblem && /Scout has this tool set to ask/.test(error.message),
    )
    await assert.rejects(
        request('grant', { ...scope, tool: ids.always, grant: 'allow' }),
        (error) => error instanceof GrantProblem && /always needs approval/.test(error.message),
    )
    await assert.rejects(request('grant', { ...scope, tool: ids.missing, grant: 'ask' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    assert.equal(puts.length, 0)
})

test('a member refusal stays a 403 and a ceiling conflict keeps the server title', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.child }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/approvals` && init.method === 'GET') return Response.json(approvals())
        if (path.endsWith('/tools') || path.includes('/tools/') || (path.endsWith('/approvals') && init.method === 'PUT')) {
            return problem(403, 'Owners and admins of this space change its bots.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const policy = await request('approvals', scope)
    assert.equal(policy.level, 'writes')
    await assert.rejects(request('tools', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(
        request('grant', { ...scope, tool: ids.builtin, grant: 'ask' }),
        (error) => error instanceof ApiError && error.status === 403,
    )
    await assert.rejects(
        request('setApprovals', { ...scope, level: 'risky', locked: false }),
        (error) => error instanceof ApiError && error.status === 403,
    )
})

test('the server still refuses a built-in grant that raced past the listed ceiling', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.child }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools` && init.method === 'GET') {
            return Response.json([tool({ grant: 'ask', ceiling: 'allow' })])
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools/${ids.builtin}` && init.method === 'PUT') {
            return problem(409, 'Scout has this tool set to ask. Raise it on Scout first.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('grant', { ...scope, tool: ids.builtin, grant: 'allow' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 409)
        assert.match(error.message, /Raise it on Scout first/)
        return true
    })
})

test('setApprovals refuses a level the server floor no longer allows', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const puts = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/approvals` && init.method === 'GET') {
            return Response.json(approvals({ available: ['writes', 'risky'], inForce: 'writes' }))
        }
        if (path === `/api/spaces/${ids.space}/approvals` && init.method === 'PUT') {
            puts.push(JSON.parse(init.body))
            return Response.json(approvals())
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        request('setApprovals', { ...scope, level: 'never', locked: false }),
        (error) => error instanceof GrantProblem && /Ask before risky actions/.test(error.message),
    )
    assert.equal(puts.length, 0)
})

function changedTool(overrides = {}) {
    return tool({
        toolId: ids.connected,
        name: 'notes.search',
        title: 'Search notes now',
        description: 'Looks in the notes server with a new filter.',
        source: 'connection',
        connectionId: ids.connection,
        connectionName: 'Notes',
        sensitivity: 'read',
        grant: 'allow',
        ceiling: 'allow',
        needsReview: true,
        definitionHash: 'hash-now',
        reviewed: {
            title: 'Search notes',
            description: 'Looks in the notes server.',
            inputSchema: '{"type":"object"}',
        },
        ...overrides,
    })
}

test('review snapshots keep the hash and last accepted definition the person must see', () => {
    assert.equal(readBotTool(changedTool()).canReview, true)
    assert.equal(readBotTool(changedTool({ definitionHash: '' })).canReview, undefined)
    const listed = readListedTool(changedTool())
    assert.equal(listed.definitionHash, 'hash-now')
    assert.equal(listed.reviewed.title, 'Search notes')
    assert.equal(listed.grant, 'allow')
    assert.throws(() => definitionHashOf({}), /current tool definition/)
    assert.equal(refuseReview(listed, 'hash-now', ids.connection).grant, 'allow')
    assert.throws(() => refuseReview(listed, 'hash-old', null), (error) => {
        assert.equal(error instanceof StaleToolReview, true)
        assert.equal(error.review.definitionHash, 'hash-now')
        assert.equal(error.review.reviewed.description, 'Looks in the notes server.')
        return true
    })
    assert.throws(() => refuseReview(readListedTool(tool()), 'hash-1', null), /built-in/)
})

test('toolChange returns the current snapshot and acceptToolChange posts that hash once', async () => {
    for (const action of ['toolChange', 'acceptToolChange']) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.child, tool: ids.connected }
    let current = changedTool()
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools` && init.method === 'GET') {
            return Response.json([current, tool()])
        }
        if (path === `/api/spaces/${ids.space}/tool-connections/${ids.connection}/tools` && init.method === 'GET') {
            return Response.json([
                {
                    id: ids.connected,
                    title: null,
                    serverHint: 'destructive',
                    definitionHash: current.definitionHash,
                    inputSchema: '{"type":"object","properties":{"q":{"type":"string"}}}',
                },
            ])
        }
        if (
            path === `/api/spaces/${ids.space}/tool-connections/${ids.connection}/tools/${ids.connected}/review` &&
            init.method === 'POST'
        ) {
            writes.push(JSON.parse(init.body))
            current = { ...current, needsReview: false, reviewed: null, definitionHash: 'hash-now' }
            return Response.json({ id: ids.connected, needsReview: false, definitionHash: 'hash-now' })
        }
        if (init.method === 'PUT') throw new Error('review must not rewrite a grant')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const review = await request('toolChange', scope)
    assert.equal(review.definitionHash, 'hash-now')
    assert.equal(review.title, '')
    assert.equal(review.serverHint, 'destructive')
    assert.equal(review.reviewed.title, 'Search notes')
    assert.equal(review.inputSchema, '{"type":"object","properties":{"q":{"type":"string"}}}')
    assert.equal(review.grant, 'allow')
    await assert.rejects(request('acceptToolChange', scope), /current tool definition/)
    await assert.rejects(
        request('acceptToolChange', { ...scope, definitionHash: 'hash-old' }),
        (error) => error instanceof StaleToolReview && error.review.definitionHash === 'hash-now',
    )
    assert.equal(writes.length, 0)
    const accepted = await request('acceptToolChange', { ...scope, definitionHash: 'hash-now' })
    assert.equal(accepted.grant, 'allow')
    assert.equal(accepted.needsReview, false)
    assert.equal('definitionHash' in accepted, false)
    assert.deepEqual(writes, [{ definitionHash: 'hash-now' }])
})

test('a stale accept reloads the snapshot, a member stays 403, and grants stay put', async () => {
    const scope = {
        account: 'owner@example.com',
        space: ids.space,
        bot: ids.child,
        tool: ids.connected,
        definitionHash: 'hash-now',
    }
    let current = changedTool()
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.child}/tools` && init.method === 'GET') {
            return Response.json([current])
        }
        if (path === `/api/spaces/${ids.space}/tool-connections/${ids.connection}/tools` && init.method === 'GET') {
            return Response.json([{ id: ids.connected, definitionHash: current.definitionHash, inputSchema: '{}' }])
        }
        if (path.endsWith('/review') && init.method === 'POST') {
            current = changedTool({
                title: 'Search notes again',
                definitionHash: 'hash-newer',
                reviewed: current.reviewed,
            })
            return problem(409, 'This tool changed again while you were reading it. Read what it says now, then accept it.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('acceptToolChange', scope), (error) => {
        assert.equal(error instanceof StaleToolReview, true)
        assert.equal(error.status, 409)
        assert.equal(error.review.definitionHash, 'hash-newer')
        assert.equal(error.review.title, 'Search notes again')
        assert.equal(error.review.grant, 'allow')
        return true
    })

    const member = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path.endsWith('/tools') || path.includes('/tool-connections/')) {
            return problem(403, 'Owners and admins of this space change its bots.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(member('toolChange', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(member('acceptToolChange', scope), (error) => error instanceof ApiError && error.status === 403)
})

test('tenant switching keeps tool grants inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/tools`) {
            await held
            return Response.json([tool()])
        }
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/tools`) {
            return Response.json([tool({ grant: 'off', title: 'Other search' })])
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('tools', { ...scope, space: 'outside', bot: ids.bot }), /another space/)
    await assert.rejects(request('tools', { ...scope, bot: 'not-a-bot' }), /Choose a bot first/)
    const pending = request('tools', { ...scope, bot: ids.bot })
    const switched = request('tools', { ...other, bot: ids.bot })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed[0].title, 'Other search')
    assert.equal(listed[0].grant, 'off')
})

test('toolChange refuses missing or mismatched connection details without exposing a mixed snapshot', async () => {
    const current = changedTool()
    for (const rows of [
        [],
        [{ id: ids.connected, inputSchema: '{}' }],
        [{ id: ids.connected, definitionHash: 'changed-between-reads', inputSchema: '{}' }],
        [{ id: ids.connected, definitionHash: current.definitionHash }],
    ]) {
        const http = {
            spaceId: ids.space,
            async request(method, path) {
                assert.equal(method, 'GET')
                return { status: 200, value: path.includes('/tool-connections/') ? rows : [current] }
            },
        }
        await assert.rejects(
            handleBotToolGrant(http, 'toolChange', { bot: ids.child, tool: ids.connected }),
            error => error instanceof ApiError && error.status === 409 && !error.review,
        )
    }
})

test('group choices isolate connections, computers and missing tools and respect both ceilings', () => {
    const linked = childTools()[2]
    const rows = readBotTools([
        ...childTools(),
        tool({ toolId: ids.missing, state: 'missing' }),
        tool({ toolId: ids.bot, name: 'local.list_files' }),
        tool({ toolId: ids.child, name: 'local.run', sensitivity: 'critical' }),
        { ...linked, toolId: ids.space, connectionId: ids.otherSpace },
        { ...linked, toolId: ids.otherSpace, connectionId: null },
        { ...linked, toolId: ids.connection, name: 'notes.write', sensitivity: 'write' },
    ])
    const groups = toolGroups(rows)
    assert.deepEqual(groups.map(({ tools }) => tools.length), [3, 2, 2, 1, 1])
    const [builtins, connection, computers, other, unknown] = groups
    assert.equal(connection.id, ids.connection)
    assert.notEqual(connection.name, other.name)
    assert.equal(computers.name, 'Your computers')
    assert.deepEqual(groupOptions(other), [])
    assert.deepEqual(groupOptions(unknown), [])
    assert.deepEqual(groupOptions({ ...builtins, tools: builtins.tools.slice(1) }), [])
    const [off, read, ask, allow] = groupOptions(builtins)
    assert.deepEqual(off.changes.map(({ tool }) => tool.toolId), [ids.builtin, ids.always])
    assert.deepEqual(read.changes.map(({ tool, grant }) => [tool.toolId, grant]), [[ids.always, 'off']])
    assert.equal(ask.active, true)
    assert.equal(allow.disabled, true)
    assert.equal(groupOptions(connection)[1].disabled, true)
    assert.deepEqual(groupOptions(computers)[1].changes.map(({ grant }) => grant), ['allow', 'off'])
    const blocked = toolGroups(readBotTools([tool({ ceiling: 'off', grant: 'off' }), childTools()[1]]))[0]
    assert.equal(groupOptions(blocked)[1].disabled, true)
    assert.equal(groupOptions(blocked)[2].active, true)
})

test('the selected bot gets one atomic PUT with only reviewed changes and no implicit retries', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.child }
    const writes = []
    const rows = [
        ...childTools().map((row) => ({ ...row, grant: 'off' })),
        tool({ toolId: ids.missing, state: 'missing' }),
        tool({ toolId: ids.bot, name: 'memory.list', grant: 'off' }),
    ]
    let refuse = true
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        assert.equal(path, `/api/spaces/${ids.space}/bots/${ids.child}/tools`)
        if (init.method === 'GET') return Response.json(rows)
        assert.equal(init.method, 'PUT')
        const body = JSON.parse(init.body)
        writes.push(body)
        if (refuse) return Response.json({}, { status: 409 })
        return Response.json(body.grants.map((edit) => ({
            ...rows.find((row) => row.toolId === edit.toolId), ...edit,
        })))
    })
    const listed = await request('tools', scope)
    const reviewed = toolGroups(listed)[0].tools
    const args = { ...scope, group: 'builtin', reviewed, choice: 'allow' }
    await assert.rejects(request('grantGroup', { ...args, choice: 'invalid' }), GrantProblem)
    await assert.rejects(request('grantGroup', { ...args, reviewed: listed }), /tools changed/)
    rows[0].ceiling = 'off'
    await assert.rejects(request('grantGroup', args), /tools changed/)
    assert.equal(writes.length, 0)
    rows[0].ceiling = 'ask'
    await assert.rejects(request('grantGroup', args), (error) => error.status === 409)
    assert.equal(writes.length, 1)
    assert.deepEqual(writes[0], { grants: [
        { toolId: ids.builtin, grant: 'ask' },
        { toolId: ids.always, grant: 'ask' },
        { toolId: ids.bot, grant: 'allow' },
    ] })
    refuse = false
    const result = await request('grantGroup', args)
    assert.equal(writes.length, 2)
    assert.deepEqual(result.map((tool) => tool.grant), ['ask', 'ask', 'allow'])
})

test('bulk changes reject duplicate targets and missing or unexpected acknowledgments', async () => {
    const linked = childTools()[2]
    const second = { ...linked, toolId: ids.bot, name: 'notes.write' }
    let rows = [linked, linked]
    let response = []
    const http = {
        spaceId: ids.space,
        request: async (method) => ({ status: 200, value: method === 'GET' ? rows : response }),
    }
    const save = () => handleBotToolGrant(http, 'grantGroup', {
        bot: ids.child, group: ids.connection, reviewed: readBotTools(rows), choice: 'ask',
    })
    await assert.rejects(save(), /listed once/)
    rows = [linked, second]
    await assert.rejects(save(), /could not be verified/)
    response = [{ ...linked, grant: 'ask' }, { ...second, grant: 'allow' }]
    await assert.rejects(save(), /Unexpected access/)
    response = [response[0], response[0]]
    await assert.rejects(save(), /Unexpected access/)
})

test('tool search matches names, descriptions and categories while grants stay unchanged', () => {
    const rows = readBotTools([
        ...childTools(),
        tool({
            toolId: ids.bot,
            name: 'local.list_files',
            title: 'List files',
            description: 'Lists files in a shared folder.',
            grant: 'ask',
        }),
        tool({
            toolId: ids.space,
            name: 'notes.write',
            title: 'Write a note',
            description: 'Appends to the notes server.',
            source: 'connection',
            connectionId: ids.connection,
            connectionName: 'Notes',
            grant: 'allow',
            ceiling: 'allow',
        }),
    ])
    const groups = toolGroups(rows)
    const titles = (query) =>
        toolSearchRows(groups, query).map((row) => ('tools' in row ? row.name : row.title))
    const snapshot = JSON.stringify(rows)

    assert.deepEqual(titles('Search the web'), ['Search the web'])
    assert.deepEqual(titles('crew.add'), ['Add a bot'])
    assert.deepEqual(titles('beneath this one'), ['Add a bot'])
    assert.deepEqual(titles('public page'), ['Search the web'])
    assert.deepEqual(titles('Built in'), ['Search the web', 'Add a bot'])
    assert.deepEqual(titles('Your computers'), ['List files'])
    assert.deepEqual(titles('Notes'), ['Search notes', 'Write a note'])
    assert.deepEqual(titles('notes server'), ['Search notes', 'Write a note'])
    assert.deepEqual(titles('  '), ['Built in', 'Notes', 'List files'])
    assert.deepEqual(titles('nebula'), [])
    assert.deepEqual(titles('  BuILt   IN    crew.add '), ['Add a bot'])
    assert.deepEqual(titles('nebula built in'), [])
    assert.deepEqual(titles('\t'), titles(''))
    const notes = toolSearchRows(groups, 'Notes').filter((row) => !('tools' in row))
    assert.equal(notes.find((row) => row.toolId === ids.space).grant, 'allow')
    assert.equal(JSON.stringify(rows), snapshot)
})

test('the bot grants editor uses search, an explicit clear control and accessible empty states', () => {
    const source = readFileSync(new URL('../src/Tools.tsx', import.meta.url), 'utf8')
    assert.match(source, /toolSearchRows,\s*type CrewTool as Tool/)
    assert.match(source, /const rows: \(Tool \| ToolGroup\)\[\] = group \? group\.tools : toolSearchRows\(groups, filter\)/)
    assert.match(source, /label="Find a tool"/)
    assert.match(source, /title="Clear search"/)
    assert.match(source, /\{!!filter && \(\s*<Button title="Clear search" press=\{clearSearch\}>/)
    assert.match(source, /function clearSearch\(\) \{\s*setFilter\(''\)\s*\}/)
    assert.match(source, /autoCapitalize="none"/)
    assert.match(source, /autoCorrect=\{false\}/)
    assert.match(source, /keyboardShouldPersistTaps="handled"/)
    assert.match(source, /accessibilityLiveRegion="polite"/)
    assert.match(source, /No matching tools\./)
    assert.match(source, /Try another word or clear the search\./)
    assert.match(source, /No tools available\./)
    assert.doesNotMatch(source, /clearButtonMode/)
    assert.doesNotMatch(source, /\[t\.name, t\.title, t\.connectionName\]/)
})

test('permission review counts actual changes and accepts object snapshots from bot listings', () => {
    assert.equal(changeSummary([{ grant: 'ask' }, { grant: 'off' }, { grant: 'ask' }]), 'Ask 2, Off 1')
    const row = changedTool()
    row.reviewed.inputSchema = { type: 'object', properties: { query: { type: 'string' } } }
    assert.deepEqual(JSON.parse(readListedTool(row).reviewed.inputSchema), row.reviewed.inputSchema)
})

test('a single grant rejects stale decisions before PUT and mismatched acknowledgments after PUT', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.child }
    const current = tool()
    let writes = 0
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (init.method === 'GET') return Response.json([current])
        assert.equal(init.method, 'PUT')
        writes++
        return Response.json(current)
    })
    const [reviewed] = await request('tools', scope)
    const args = { ...scope, tool: current.toolId, grant: 'off', reviewed }
    current.ceiling = 'ask'
    await assert.rejects(request('grant', args), error => error.status === 409)
    assert.equal(writes, 0)
    current.ceiling = 'allow'
    await assert.rejects(request('grant', args), /verify this change/)
    assert.equal(writes, 1)
})

test('a single connected tool keeps the connection identity in Crew and saves as one checked batch', async () => {
    const linked = { ...childTools()[2], needsReview: false }
    const writes = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            assert.equal(path, '/api/spaces/' + ids.space + '/bots/' + ids.child + '/tools')
            if (method === 'GET') return { status: 200, value: [linked] }
            writes.push(body)
            return { status: 200, value: [{ ...linked, grant: 'ask' }] }
        },
    }
    const args = { bot: ids.child, connection: ids.connection }
    const rows = await handleBotToolGrant(http, 'tools', args)
    const [group] = toolSearchRows(toolGroups(rows), '')
    assert.equal(group.id, ids.connection)
    assert.equal(groupOptions(group, true).find(option => option.choice === 'ask').changes.length, 1)
    assert.equal(accessSummary(rows), 'Off')
    const changes = wholeConnection(rows, 'ask')
    assert.deepEqual(changes, { [ids.connected]: 'ask' })
    const saved = await handleBotToolGrant(http, 'grantGroup', {
        bot: ids.child, group: group.id, reviewed: rows, changes,
    })
    assert.equal(accessSummary(saved), 'Ask')
    assert.deepEqual(writes, [{ grants: [{ toolId: ids.connected, grant: 'ask' }] }])
})

test('bulk Allow respects limits and replaces drafts without changing missing tools', () => {
    const linked = { ...childTools()[2], ceiling: 'allow', grant: 'off', needsReview: false }
    const tools = readBotTools([
        linked,
        { ...linked, toolId: ids.always, alwaysAsks: true },
        { ...linked, toolId: ids.bot, ceiling: 'ask' },
        { ...linked, toolId: ids.builtin, ceiling: 'off' },
        { ...linked, toolId: ids.missing, state: 'missing', grant: 'ask' },
    ])
    const [group] = toolGroups(tools)
    const options = changes => connectionOptions({ group, changes })
    const initial = options({})
    assert.deepEqual(initial.map(o => o.choice), ['off', 'ask', 'allow'])
    assert.equal(initial[0].active, true)
    const { changes } = initial[2]
    assert.deepEqual(changes, { [ids.connected]: 'allow', [ids.always]: 'ask', [ids.bot]: 'ask' })
    assert.equal(options(changes)[2].active, true)
    assert.deepEqual(options(changes)[0].changes, {})
    assert.equal(options({ [ids.connected]: 'allow' }).some(o => o.active), false)
    const restricted = { ...group, tools: tools.slice(1) }
    assert.equal(connectionOptions({ group: restricted, changes: {} })[2].disabled, true)
})

test('assignments match the whole catalog by stable IDs, state and version, never titles or list order', () => {
    const linked = childTools()[2]
    const rows = readBotTools([
        linked,
        { ...linked, toolId: ids.bot, connectionId: ids.otherSpace },
        { ...linked, toolId: ids.always, grant: 'allow', needsReview: false },
        { ...linked, toolId: ids.missing, state: 'missing', grant: 'ask' },
        { ...linked, toolId: ids.builtin, connectionId: null },
    ], true)
    const catalog = [rows[3], rows[2], rows[0]].map(t => ({ ...t, id: t.toolId }))
    const { tools } = connectionGroup(ids.connection, catalog, rows)
    assert.deepEqual(tools.map(t => t.toolId), [ids.connected, ids.always, ids.missing])
    assert.equal(accessSummary(tools), 'Custom')
    assert.deepEqual(wholeConnection(tools, 'off'), { [ids.always]: 'off' })
    assert.deepEqual(wholeConnection(tools, 'ask'), { [ids.connected]: 'ask', [ids.always]: 'ask' })
    assert.equal(accessSummary(tools, wholeConnection(tools, 'ask')), 'Ask')
    assert.equal(accessSummary([rows[3]]), 'Unavailable')
    assert.throws(() => connectionGroup(ids.connection, [], []), GrantProblem)
    for (const other of [
        catalog.slice(1), [...catalog, catalog[0]], [catalog[0], catalog[0], catalog[2]],
        [{ ...catalog[0], state: 'available' }, ...catalog.slice(1)],
        [{ ...catalog[0], definitionHash: 'another-version' }, ...catalog.slice(1)],
    ]) assert.throws(() => connectionGroup(ids.connection, other, rows), /Tools changed/)
})

test('custom batch changes preserve unrelated grants and reject stale, unavailable or out-of-scope choices', async () => {
    const linked = childTools()[2]
    const second = { ...linked, toolId: ids.always, alwaysAsks: true, grant: 'ask' }
    const rows = [
        linked, second, { ...linked, toolId: ids.missing, state: 'missing' },
        { ...linked, toolId: ids.bot, ceiling: 'off' },
        { ...linked, toolId: ids.builtin, connectionId: ids.otherSpace },
    ]
    let current = rows
    const writes = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            if (method === 'GET') return { status: 200, value: current }
            assert.equal(method, 'PUT')
            assert.ok(path.endsWith('/tools'))
            writes.push(body)
            return { status: 200, value: [{ ...linked, grant: 'ask' }] }
        },
    }
    const reviewed = readBotTools(rows, true).filter(t => t.groupId === ids.connection)
    const save = changes => handleBotToolGrant(http, 'grantGroup', {
        bot: ids.child, group: ids.connection, reviewed, changes,
    })
    for (const bad of [
        {}, { [ids.always]: 'allow' }, { [ids.bot]: 'ask' }, { [ids.builtin]: 'ask' },
        { [ids.missing]: 'ask' }, { [ids.connected]: 'unknown' },
    ]) await assert.rejects(save(bad), GrantProblem)
    const change = { [ids.connected]: 'ask' }
    for (const other of [
        [...rows, { ...linked, toolId: ids.space }],
        [{ ...linked, definitionHash: 'another-version' }, ...rows.slice(1)],
        [{ ...linked, needsReview: false }, ...rows.slice(1)],
        [{ ...linked, grant: 'allow' }, ...rows.slice(1)],
    ]) {
        current = other
        await assert.rejects(save(change), error => error.status === 409)
    }
    assert.equal(writes.length, 0)
    current = rows
    const [saved] = await save(change)
    assert.equal(saved.needsReview, true)
    assert.deepEqual(writes, [{ grants: [{ toolId: ids.connected, grant: 'ask' }] }])
})
