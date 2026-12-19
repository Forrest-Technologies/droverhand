import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { DefinitionProblem } from '../src/botDefinition.ts'
import {
    beneathOf,
    botIdOf,
    childrenOf,
    descendantsOf,
    parentIdOf,
    planRemove,
    readCrewPlaces,
    toCrewBot,
    readLifecycleBot,
} from '../src/botLifecycle.ts'
import { botLifecycleActions, handleBotLifecycle } from '../src/botLifecycleHandlers.ts'
import { readInstructionPreview } from '../src/spaceInstructions.ts'
import { handleSpaceInstructions, spaceInstructionActions } from '../src/spaceInstructionsHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    copy: '12121212-1212-4121-8121-121212121212',
    parent: '13131313-1313-4131-8131-131313131313',
    child: '14141414-1414-4141-8141-141414141414',
    grandchild: '15151515-1515-4151-8151-151515151515',
    connection: '22222222-2222-4222-8222-222222222222',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    block: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
}

function detail(overrides = {}) {
    return {
        id: ids.bot,
        name: 'Scout',
        handle: 'scout',
        handleChosen: false,
        avatar: { emoji: 'S', fileId: null, sheetFileId: null, sheet: null, liveFace: false },
        descriptionForBots: 'Watches the ridge',
        instructions: 'Be brief.',
        modelConnectionId: ids.connection,
        model: 'night-planner',
        modelSettings: {
            temperature: 0.7,
            maxOutputTokens: 4096,
            reasoningEffort: 'low',
            webSearch: 'off',
            structuredOutput: false,
            fallbacks: [],
            useSpaceFallbacks: true,
        },
        memorySettings: {
            enabled: false,
            compaction: 'summarization',
            compactAtTokens: null,
            compactAtPercent: null,
            keepRecentMessages: 6,
            maxNoteCharacters: 2000,
            maxNotesCharacters: 20000,
        },
        sandboxPolicy: 'private',
        sandboxSettings: {
            network: 'off',
            allowedHosts: [],
            idleTimeoutMinutes: null,
            desktop: false,
            screenReader: null,
            size: 'standard',
            cpu: null,
            memoryMb: 2048,
        },
        sandboxSharedWith: [],
        status: 'active',
        parentBotId: ids.parent,
        depth: 1,
        buildLimits: { maxChildren: null, maxDepthBelow: null },
        runLimits: { maxSteps: 20, maxTokens: null, maxDelegations: 2, maxJudgedChecks: 4 },
        createdByUserId: null,
        createdByBotId: null,
        acceptsBotRequests: true,
        suggestRules: true,
        initiativeAllowed: true,
        voice: null,
        ignoresSpaceInstructions: false,
        approvalLevel: 'space',
        simliFaceId: null,
        talkingAvatarId: null,
        ...overrides,
    }
}

function instructions(overrides = {}) {
    return {
        defaultStyle: 'Concise',
        blocks: [
            { id: ids.block, name: 'House rules', text: 'Keep answers short.', enabled: true },
            { id: null, name: 'Draft tone', text: 'Stay quiet.', enabled: false },
        ],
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

test('lifecycle projections keep Crew bot and status shapes', () => {
    assert.equal(botIdOf({ bot: ids.bot }), ids.bot)
    assert.equal(parentIdOf({ parent: null }), null)
    assert.equal(parentIdOf({ parent: '' }), null)
    assert.equal(parentIdOf({ parentBotId: ids.parent }), ids.parent)
    const bot = toCrewBot(readLifecycleBot(detail()))
    assert.equal(bot.id, ids.bot)
    assert.equal(bot.status, 'active')
    assert.equal(bot.parentBotId, ids.parent)
    assert.equal(bot.emoji, 'S')
    assert.equal(bot.purpose, 'Watches the ridge')
    assert.equal('instructions' in bot, false)
    const preview = readInstructionPreview(instructions())
    assert.equal(preview.shared.defaultStyle, 'Concise')
    assert.equal(preview.shared.blocks[1].enabled, false)
    assert.equal(preview.blockLimit, 20)
    assert.equal(preview.nameLimit, 100)
    assert.equal(preview.textLimit, 8000)
    assert.equal(preview.limit, 4000)
})

test('handlers pause, resume, move, duplicate, and preview instructions on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/pause` && method === 'POST') {
            return { status: 200, value: detail({ status: 'paused' }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/resume` && method === 'POST') {
            return { status: 200, value: detail({ status: 'active' }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/parent` && method === 'PUT') {
            assert.deepEqual(body, { parentBotId: null })
            return { status: 200, value: detail({ parentBotId: null, depth: 0 }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/duplicate` && method === 'POST') {
            return {
                status: 201,
                value: detail({
                    id: ids.copy,
                    name: 'Scout copy',
                    handle: 'scout-copy',
                    parentBotId: null,
                    depth: 0,
                    status: 'active',
                }),
            }
        }
        if (path === `/api/spaces/${ids.space}/instructions` && method === 'GET') {
            return { status: 200, value: instructions() }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    assert.deepEqual(await handleBotLifecycle(http, 'pauseBot', { bot: ids.bot }), { status: 'paused' })
    assert.deepEqual(await handleBotLifecycle(http, 'resumeBot', { bot: ids.bot }), { status: 'active' })
    const moved = await handleBotLifecycle(http, 'moveBot', { bot: ids.bot, parent: null })
    assert.equal(moved.parentBotId, undefined)
    const copy = await handleBotLifecycle(http, 'duplicateBot', { bot: ids.bot })
    assert.equal(copy.id, ids.copy)
    assert.equal(copy.name, 'Scout copy')
    assert.equal(copy.status, 'active')
    const preview = await handleSpaceInstructions(http, 'instructions')
    assert.equal(preview.shared.blocks[0].name, 'House rules')
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/pause`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/resume`,
            `PUT /api/spaces/${ids.space}/bots/${ids.bot}/parent`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/duplicate`,
            `GET /api/spaces/${ids.space}/instructions`,
        ],
    )
})

test('the transport maps Crew lifecycle and instruction preview through the chosen space', async () => {
    for (const action of [...botLifecycleActions, ...spaceInstructionActions]) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/pause`) {
            return Response.json(detail({ status: 'paused' }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/resume`) {
            return Response.json(detail({ status: 'active' }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/parent`) {
            assert.equal(JSON.parse(init.body).parentBotId, ids.parent)
            return Response.json(detail({ parentBotId: ids.parent }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/duplicate`) {
            return Response.json(
                detail({ id: ids.copy, name: 'Scout copy', handle: 'scout-copy', parentBotId: null, status: 'active' }),
                { status: 201 },
            )
        }
        if (path === `/api/spaces/${ids.space}/instructions`) return Response.json(instructions())
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    assert.deepEqual(await request('pauseBot', { ...scope, bot: ids.bot }), { status: 'paused' })
    assert.deepEqual(await request('resumeBot', { ...scope, bot: ids.bot }), { status: 'active' })
    const moved = await request('moveBot', { ...scope, bot: ids.bot, parent: ids.parent })
    assert.equal(moved.parentBotId, ids.parent)
    const copy = await request('duplicateBot', { ...scope, bot: ids.bot })
    assert.equal(copy.id, ids.copy)
    const preview = await request('instructions', scope)
    assert.equal(preview.shared.blocks.length, 2)
    assert.equal(preview.shared.defaultStyle, 'Concise')
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('tenant switching keeps lifecycle and instruction reads inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/pause`) {
            await held
            return Response.json(detail({ status: 'paused' }))
        }
        if (path === `/api/spaces/${ids.otherSpace}/instructions`) {
            return Response.json(instructions({ defaultStyle: 'Other' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('pauseBot', { ...scope, space: 'outside', bot: ids.bot }), /another space/)
    await assert.rejects(request('duplicateBot', { ...scope, bot: 'not-a-bot' }), /bot of this space/)
    await assert.rejects(request('moveBot', { ...scope, bot: ids.bot, parent: 'not-a-parent' }), /parent bot/)
    const pending = request('pauseBot', { ...scope, bot: ids.bot })
    const switched = request('instructions', other)
    release()
    await assert.rejects(pending, /session changed/)
    const preview = await switched
    assert.equal(preview.shared.defaultStyle, 'Other')
})

test('a member refusal stays a 403 and a missing bot is not an empty success', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/instructions`) return Response.json(instructions())
        if (path.endsWith('/pause') || path.endsWith('/resume') || path.endsWith('/duplicate') || path.endsWith('/parent')) {
            return problem(403, 'Owners and admins of this space change its bots.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const preview = await request('instructions', scope)
    assert.equal(preview.shared.blocks[0].name, 'House rules')
    await assert.rejects(request('pauseBot', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(request('resumeBot', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(request('moveBot', { ...scope, parent: null }), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(request('duplicateBot', scope), (error) => error instanceof ApiError && error.status === 403)
})

function crew(overrides = []) {
    return [
        { id: ids.parent, name: 'Marshal', parentBotId: null },
        { id: ids.bot, name: 'Scout', parentBotId: ids.parent },
        { id: ids.child, name: 'Ridge', parentBotId: ids.bot },
        { id: ids.grandchild, name: 'Path', parentBotId: ids.child },
        ...overrides,
    ]
}

test('remove planning requires an explicit keep or remove when bots sit beneath', () => {
    const bots = readCrewPlaces(crew())
    assert.equal(beneathOf({}), null)
    assert.equal(beneathOf({ beneath: 'keep' }), 'keep')
    assert.equal(beneathOf({ beneath: 'remove' }), 'remove')
    assert.throws(() => beneathOf({ beneath: true }), /keep or remove/)
    assert.throws(() => beneathOf({ beneath: 'cascade' }), /keep or remove/)
    assert.deepEqual(
        childrenOf(bots, ids.bot).map((bot) => bot.id),
        [ids.child],
    )
    assert.deepEqual(
        descendantsOf(bots, ids.bot).map((bot) => bot.id),
        [ids.child, ids.grandchild],
    )
    assert.throws(() => planRemove(bots, ids.bot, null), /Choose whether they are removed with it or kept/)
    assert.equal(planRemove(bots, ids.bot, 'keep').beneath, 'keep')
    assert.throws(() => planRemove(bots, ids.child, null), /1 bot directly beneath/)
    assert.equal(planRemove(bots, ids.grandchild, null).beneath, null)
})

test('removeBot lists the crew, refuses a missing beneath choice, and deletes once', async () => {
    const deletes = []
    const http = client(async ({ method, path }) => {
        if (path === `/api/spaces/${ids.space}/bots` && method === 'GET') return { status: 200, value: crew() }
        if (method === 'DELETE') {
            deletes.push(path)
            return { status: 204, value: undefined }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(handleBotLifecycle(http, 'removeBot', { bot: ids.bot }), /kept and moved up/)
    assert.equal(deletes.length, 0)
    assert.deepEqual(await handleBotLifecycle(http, 'removeBot', { bot: ids.bot, beneath: 'keep' }), {
        id: ids.bot,
        removed: true,
        beneath: 'keep',
    })
    assert.deepEqual(await handleBotLifecycle(http, 'removeBot', { bot: ids.grandchild }), {
        id: ids.grandchild,
        removed: true,
        beneath: null,
    })
    assert.deepEqual(deletes, [
        `/api/spaces/${ids.space}/bots/${ids.bot}?beneath=keep`,
        `/api/spaces/${ids.space}/bots/${ids.grandchild}`,
    ])
})

test('the transport removes a bot only with the chosen beneath query and never retries DELETE', async () => {
    assert.ok(implementedActions.includes('removeBot'))
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = `${new URL(url).pathname}${new URL(url).search}`
        seen.push(`${init.method} ${path}`)
        if (new URL(url).pathname === '/api/antiforgery') return Response.json({})
        if (new URL(url).pathname === '/api/sign-in') return Response.json(ownerSession())
        if (new URL(url).pathname === `/api/spaces/${ids.space}/bots` && init.method === 'GET') {
            return Response.json(crew())
        }
        if (init.method === 'DELETE' && new URL(url).pathname === `/api/spaces/${ids.space}/bots/${ids.bot}`) {
            assert.equal(new URL(url).search, '?beneath=remove')
            return new Response(null, { status: 204 })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('removeBot', { ...scope, bot: ids.bot }), /kept and moved up/)
    await assert.rejects(request('removeBot', { ...scope, bot: ids.bot, beneath: 'all' }), /keep or remove/)
    const removed = await request('removeBot', { ...scope, bot: ids.bot, beneath: 'remove' })
    assert.deepEqual(removed, { id: ids.bot, removed: true, beneath: 'remove' })
    assert.equal(seen.filter((entry) => entry.startsWith('DELETE ')).length, 1)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('a failed remove is not retried, a missing bot is 404, and a member stays 403', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.grandchild }
    let deletes = 0
    const failing = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots` && init.method === 'GET') return Response.json(crew())
        if (init.method === 'DELETE') {
            deletes += 1
            return problem(500, 'The server could not remove the bot.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(failing('removeBot', scope), (error) => error instanceof ApiError && error.status === 500)
    assert.equal(deletes, 1)

    const missing = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots` && init.method === 'GET') {
            return Response.json(crew().filter((bot) => bot.id !== ids.grandchild))
        }
        if (init.method === 'DELETE') throw new Error('DELETE must not run for a missing bot')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(missing('removeBot', scope), (error) => error instanceof ApiError && error.status === 404)

    const member = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/bots` && init.method === 'GET') return Response.json(crew())
        if (init.method === 'DELETE') return problem(403, 'Owners and admins of this space change its bots.')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(member('removeBot', scope), (error) => error instanceof ApiError && error.status === 403)
})

test('lifecycle refusals keep the server title and unreadable answers fail closed', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/pause')) return { status: 400, value: { title: 'This bot is already paused.' } }
        if (path.endsWith('/duplicate')) return { status: 200, value: { id: ids.copy } }
        if (path.endsWith('/instructions')) return { status: 200, value: { blocks: 'nope' } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleBotLifecycle(http, 'pauseBot', { bot: ids.bot }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        return true
    })
    await assert.rejects(handleBotLifecycle(http, 'duplicateBot', { bot: ids.bot }), DefinitionProblem)
    await assert.rejects(handleSpaceInstructions(http, 'instructions'), DefinitionProblem)
    await assert.rejects(handleBotLifecycle(http, 'tools', { bot: ids.bot }), /no HTTP mapping/)
    await assert.rejects(handleSpaceInstructions(http, 'choosePortrait'), /no HTTP mapping/)
})

test('remove refuses to delete if the team changed after the confirmation opened', async () => {
    const http = client(() => ({ status: 200, value: crew() }))
    await assert.rejects(handleBotLifecycle(http, 'removeBot', {
        bot: ids.bot, beneath: 'remove', reviewedCrew: crew().slice(0, -1),
    }), /crew changed/)
    assert.deepEqual(http.calls.map(call => call.method), ['GET'])
})
