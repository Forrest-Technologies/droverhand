import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { DefinitionProblem } from '../src/botDefinition.ts'
import { changes } from '../src/instructions.ts'
import { readReplyStyle, outputStylePresets } from '../src/accountStyle.ts'
import { handleReplyStyle, replyStyleActions, StaleReplyStyle } from '../src/accountStyleHandlers.ts'
import {
    editsOf,
    instructionWrite,
    readInstructionPreview,
    StaleInstructions,
} from '../src/spaceInstructions.ts'
import { handleSpaceInstructions, spaceInstructionActions } from '../src/spaceInstructionsHandlers.ts'
import { readVoiceOptions } from '../src/voiceOptions.ts'
import { handleVoiceOptions, voiceOptionActions } from '../src/voiceOptionsHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    block: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    connection: '22222222-2222-4222-8222-222222222222',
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

function voice(overrides = {}) {
    return {
        listen: {
            sources: [
                {
                    connectionId: ids.connection,
                    connectionName: 'Night',
                    model: 'whisper',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.connection,
                connectionName: 'Night',
                model: 'whisper',
                voice: null,
                isServer: false,
                isPrivateAddress: false,
                automatic: true,
            },
        },
        speak: {
            sources: [
                {
                    connectionId: null,
                    connectionName: 'This server',
                    model: 'reader',
                    isServer: true,
                    isPrivateAddress: false,
                    allowCustomVoice: true,
                },
            ],
            selected: {
                connectionId: null,
                connectionName: 'This server',
                model: 'reader',
                voice: 'Echo',
                isServer: true,
                isPrivateAddress: false,
                automatic: false,
            },
        },
        live: { sources: [], selected: null },
        cellular: null,
        limits: { maxRecordingBytes: 1048576, maxReadAloudCharacters: 4000, maxCallMinutes: null },
        ...overrides,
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

test('reply style, instruction writes, and voice options are registered pilot actions', () => {
    for (const action of [...replyStyleActions, ...spaceInstructionActions, ...voiceOptionActions]) {
        assert.ok(implementedActions.includes(action))
    }
})

test('reply style projects the account text, native presets, and field limit', () => {
    const personal = readReplyStyle({ text: 'Keep answers short.' })
    assert.equal(personal.style, 'Keep answers short.')
    assert.equal(personal.limit, 4000)
    assert.deepEqual(
        personal.presets.map((preset) => preset.name),
        outputStylePresets.map((preset) => preset.name),
    )
    assert.equal(personal.presets[0].text, outputStylePresets[0].text)
    assert.throws(() => readReplyStyle({ style: 'nope' }), DefinitionProblem)
})

test('voice options keep Preferences slot fields and drop a missing cellular slot', () => {
    const options = readVoiceOptions(voice())
    assert.equal(options.listen.selected.connectionName, 'Night')
    assert.equal(options.listen.selected.automatic, true)
    assert.equal(options.listen.selected.model, 'whisper')
    assert.equal(options.speak.selected.voice, 'Echo')
    assert.equal(options.speak.selected.isServer, true)
    assert.equal(options.live.sources.length, 0)
    assert.equal(options.live.selected, undefined)
    assert.equal(options.cellular, undefined)
    assert.equal(options.limits.maxRecordingBytes, 1048576)
    assert.equal(options.limits.maxReadAloudCharacters, 4000)
    assert.equal('maxCallMinutes' in options.limits, false)
    assert.throws(() => readVoiceOptions({ listen: {}, speak: {}, live: {}, limits: {} }), DefinitionProblem)
})

test('instruction writes send only the edited part and keep the stored remainder', () => {
    const current = readInstructionPreview(instructions()).shared
    const styleOnly = instructionWrite(current, { defaultStyle: 'Plain' })
    assert.deepEqual(styleOnly, { blocks: null, defaultStyle: 'Plain' })
    const nextBlocks = current.blocks.map((block, index) => (index === 1 ? { ...block, enabled: true } : block))
    const blocksOnly = instructionWrite(current, { blocks: nextBlocks })
    assert.equal(blocksOnly.defaultStyle, null)
    assert.equal(blocksOnly.blocks[1].enabled, true)
    assert.equal(blocksOnly.blocks[0].id, ids.block)
    assert.equal(instructionWrite(current, { defaultStyle: current.defaultStyle, blocks: current.blocks }), null)
    const edits = changes(current, { defaultStyle: 'Plain', blocks: current.blocks })
    assert.deepEqual(edits, { defaultStyle: 'Plain' })
    assert.deepEqual(editsOf({ edits }), { defaultStyle: 'Plain' })
})

test('handlers read and write reply style, instructions, and voice options on v1 paths', async () => {
    let style = 'Keep answers short.'
    let stored = instructions()
    const http = client(async ({ method, path, body }) => {
        if (path === '/api/account/style' && method === 'GET') return { status: 200, value: { text: style } }
        if (path === '/api/account/style' && method === 'PUT') {
            style = String(body.text).trim()
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/instructions` && method === 'GET') {
            return { status: 200, value: stored }
        }
        if (path === `/api/spaces/${ids.space}/instructions` && method === 'PUT') {
            stored = {
                defaultStyle: body.defaultStyle ?? stored.defaultStyle,
                blocks: body.blocks ?? stored.blocks,
            }
            return { status: 200, value: stored }
        }
        if (path === `/api/spaces/${ids.space}/voice/options` && method === 'GET') {
            return { status: 200, value: voice() }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const personal = await handleReplyStyle(http, 'replyStyle')
    assert.equal(personal.style, 'Keep answers short.')
    const savedStyle = await handleReplyStyle(http, 'setReplyStyle', {
        style: '  Use numbered steps.  ',
        previous: personal.style,
    })
    assert.equal(savedStyle.style, 'Use numbered steps.')
    const preview = await handleSpaceInstructions(http, 'instructions')
    const saved = await handleSpaceInstructions(http, 'setInstructions', {
        previous: preview.shared,
        edits: { defaultStyle: 'Plain' },
    })
    assert.equal(saved.shared.defaultStyle, 'Plain')
    assert.equal(saved.shared.blocks[0].name, 'House rules')
    assert.equal(saved.shared.blocks[1].enabled, false)
    const options = await handleVoiceOptions(http, 'voiceOptions')
    assert.equal(options.speak.selected.voice, 'Echo')
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            'GET /api/account/style',
            'GET /api/account/style',
            'PUT /api/account/style',
            'GET /api/account/style',
            `GET /api/spaces/${ids.space}/instructions`,
            `GET /api/spaces/${ids.space}/instructions`,
            `PUT /api/spaces/${ids.space}/instructions`,
            `GET /api/spaces/${ids.space}/voice/options`,
        ],
    )
    assert.deepEqual(http.calls.find((call) => call.method === 'PUT' && call.path.endsWith('/instructions')).body, {
        blocks: null,
        defaultStyle: 'Plain',
    })
})

test('a stale previous draft is refused before a write', async () => {
    const http = client(async ({ method, path }) => {
        if (path === '/api/account/style' && method === 'GET') return { status: 200, value: { text: 'Someone else wrote this.' } }
        if (path === `/api/spaces/${ids.space}/instructions` && method === 'GET') {
            return { status: 200, value: instructions({ defaultStyle: 'Changed' }) }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(
        handleReplyStyle(http, 'setReplyStyle', { style: 'Mine', previous: 'Keep answers short.' }),
        StaleReplyStyle,
    )
    await assert.rejects(
        handleSpaceInstructions(http, 'setInstructions', {
            previous: readInstructionPreview(instructions()).shared,
            edits: { defaultStyle: 'Plain' },
        }),
        StaleInstructions,
    )
    assert.equal(
        http.calls.some((call) => call.method === 'PUT'),
        false,
    )
})

test('the transport maps Preferences saves through the chosen account and space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    let style = ''
    let stored = instructions()
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === '/api/account/style' && init.method === 'GET') return Response.json({ text: style })
        if (path === '/api/account/style' && init.method === 'PUT') {
            style = JSON.parse(init.body).text.trim()
            return new Response(null, { status: 204 })
        }
        if (path === `/api/spaces/${ids.space}/instructions` && init.method === 'GET') return Response.json(stored)
        if (path === `/api/spaces/${ids.space}/instructions` && init.method === 'PUT') {
            const body = JSON.parse(init.body)
            stored = {
                defaultStyle: body.defaultStyle ?? stored.defaultStyle,
                blocks: body.blocks ?? stored.blocks,
            }
            return Response.json(stored)
        }
        if (path === `/api/spaces/${ids.space}/voice/options`) return Response.json(voice())
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const personal = await request('replyStyle', scope)
    assert.equal(personal.style, '')
    assert.equal(personal.presets.length, 3)
    await request('setReplyStyle', { ...scope, style: 'Keep answers short.', previous: personal.style })
    const preview = await request('instructions', scope)
    await request('setInstructions', {
        ...scope,
        previous: preview.shared,
        edits: changes(preview.shared, {
            defaultStyle: preview.shared.defaultStyle,
            blocks: preview.shared.blocks.map((block, index) => (index === 0 ? { ...block, enabled: false } : block)),
        }),
    })
    const options = await request('voiceOptions', scope)
    assert.equal(options.listen.sources.length, 1)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
    assert.ok(seen.includes('GET /api/account/style'))
    assert.ok(seen.includes(`GET /api/spaces/${ids.space}/voice/options`))
})

test('member refusals stay 403 and another space never receives the write', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === '/api/account/style') return Response.json({ text: '' })
        if (path === `/api/spaces/${ids.space}/instructions` && init.method === 'GET') return Response.json(instructions())
        if (path === `/api/spaces/${ids.space}/instructions` && init.method === 'PUT') {
            return problem(403, 'Owners and admins of this space change its instructions.')
        }
        if (path === `/api/spaces/${ids.space}/voice/options`) return Response.json(voice())
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const preview = await request('instructions', scope)
    await assert.rejects(
        request('setInstructions', { ...scope, previous: preview.shared, edits: { defaultStyle: 'Nope' } }),
        (error) => error instanceof ApiError && error.status === 403,
    )
    const options = await request('voiceOptions', scope)
    assert.equal(options.speak.selected.model, 'reader')
    await assert.rejects(request('voiceOptions', { ...scope, space: 'outside' }), /another space/)
})

test('a session change drops an in-flight voice read', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/voice/options`) {
            await held
            return Response.json(voice())
        }
        if (path === `/api/spaces/${ids.otherSpace}/voice/options`) {
            return Response.json(voice({ speak: { sources: [], selected: null } }))
        }
        throw new Error(`unexpected ${path}`)
    })
    const pending = request('voiceOptions', scope)
    const switched = request('voiceOptions', other)
    release()
    await assert.rejects(pending, /session changed/)
    const options = await switched
    assert.equal(options.speak.sources.length, 0)
})

test('unreadable answers fail closed and unmapped voice writes stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path === '/api/account/style') return { status: 200, value: { style: 'nope' } }
        if (path.endsWith('/instructions')) return { status: 200, value: { blocks: 'nope' } }
        if (path.endsWith('/voice/options')) return { status: 200, value: { listen: [] } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleReplyStyle(http, 'replyStyle'), DefinitionProblem)
    await assert.rejects(handleSpaceInstructions(http, 'instructions'), DefinitionProblem)
    await assert.rejects(handleVoiceOptions(http, 'voiceOptions'), DefinitionProblem)
    await assert.rejects(handleVoiceOptions(http, 'saveVoiceSettings'), /no HTTP mapping/)
    await assert.rejects(handleReplyStyle(http, 'instructions'), /no HTTP mapping/)
})
