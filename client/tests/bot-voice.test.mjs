import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { DefinitionProblem, StaleDefinition } from '../src/botDefinition.ts'
import {
    BotVoiceProblem,
    avatarWrite,
    nextAvatar,
    nextSlots,
    readSimliFaces,
    readVoiceList,
    resetSlots,
    voiceWrite,
} from '../src/botVoice.ts'
import { botVoiceActions, handleBotVoice } from '../src/botVoiceHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    face: '55555555-5555-4555-8555-555555555555',
    otherFace: '66666666-6666-4666-8666-666666666666',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

const speakChoice = { connectionId: ids.connection, model: 'tts-2', voice: 'verse' }
const liveChoice = { connectionId: ids.connection, model: 'realtime-2', voice: 'ash' }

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

function detail(overrides = {}) {
    return {
        id: ids.bot,
        name: 'Scout',
        handle: 'scout',
        handleChosen: false,
        avatar: { emoji: null, fileId: null, sheetFileId: null, sheet: null, liveFace: false },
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
        parentBotId: null,
        depth: 0,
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

function options() {
    return {
        listen: { sources: [], selected: null },
        speak: {
            sources: [
                {
                    connectionId: ids.connection,
                    connectionName: 'Night',
                    model: 'tts-2',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.connection,
                connectionName: 'Night',
                model: 'tts-2',
                voice: 'alloy',
                isServer: false,
                isPrivateAddress: false,
                automatic: true,
            },
        },
        live: {
            sources: [
                {
                    connectionId: ids.connection,
                    connectionName: 'Night',
                    model: 'realtime-2',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.connection,
                connectionName: 'Night',
                model: 'realtime-2',
                voice: 'alloy',
                isServer: false,
                isPrivateAddress: false,
                automatic: true,
            },
        },
        limits: { maxRecordingBytes: 1048576, maxReadAloudCharacters: 4000, maxCallMinutes: 15 },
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

function kept(body) {
    for (const key of [
        'name',
        'handle',
        'avatar',
        'descriptionForBots',
        'instructions',
        'modelConnectionId',
        'model',
        'modelSettings',
        'memorySettings',
        'sandboxPolicy',
        'sandboxSettings',
        'runLimits',
        'approvalLevel',
    ]) {
        assert.equal(body[key], null, key)
    }
}

test('bot voice actions are registered on the shared transport', () => {
    for (const action of botVoiceActions) assert.equal(implementedActions.includes(action), true)
})

test('voice writes keep unrelated definition fields and reset both slots together', () => {
    const inherited = { speak: null, live: null }
    const spoken = nextSlots(inherited, { speak: speakChoice })
    assert.deepEqual(spoken, { speak: speakChoice, live: null })
    const both = nextSlots(spoken, { live: liveChoice })
    assert.deepEqual(resetSlots(both, { slot: 'speak' }), { speak: null, live: liveChoice })
    const cleared = voiceWrite(resetSlots(both, {}))
    assert.deepEqual(cleared.voice, { speak: null, live: null })
    kept(cleared)
    assert.equal(cleared.simliFaceId, null)
    assert.equal(cleared.talkingAvatarId, null)
    assert.throws(() => nextSlots(inherited, {}), BotVoiceProblem)
    assert.throws(() => nextSlots(inherited, { speak: { connectionId: ids.connection, model: '' } }), BotVoiceProblem)
    assert.deepEqual(readVoiceList([{ id: 'verse', name: 'Verse' }]), [{ id: 'verse', name: 'Verse' }])
})

test('avatar writes clear the other provider and leave voice stored', () => {
    const saved = detail({ talkingAvatarId: 'ava4', avatar: { emoji: null, fileId: null, sheetFileId: null, sheet: null, liveFace: true } })
    const next = nextAvatar({ provider: 'simli', simliFaceId: ids.face }, saved)
    assert.deepEqual(next, { simliFaceId: ids.face, talkingAvatarId: null })
    const body = avatarWrite({ provider: 'simli', simliFaceId: ids.face }, saved)
    assert.equal(body.simliFaceId, ids.face)
    assert.equal(body.talkingAvatarId, '')
    assert.equal(body.voice, null)
    kept(body)
    const cleared = avatarWrite({ provider: 'none' }, saved)
    assert.equal(cleared.simliFaceId, null)
    assert.equal(cleared.talkingAvatarId, '')
    assert.deepEqual(readSimliFaces([{ id: ids.face, name: 'Fixture face' }]), [{ id: ids.face, name: 'Fixture face' }])
    assert.throws(() => nextAvatar({ simliFaceId: 'not-a-face' }, saved), BotVoiceProblem)
    assert.throws(() => nextAvatar({ talkingAvatarId: 'bad id' }, saved), BotVoiceProblem)
})

test('handlers load overrides, list voices, and refuse a stale previous draft', async () => {
    let stored = detail({ voice: { speak: speakChoice, live: null } })
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition` && method === 'GET') {
            return { status: 200, value: stored }
        }
        if (path === `/api/spaces/${ids.space}/voice/options`) return { status: 200, value: options() }
        if (path.startsWith(`/api/spaces/${ids.space}/voice/voices`)) {
            return { status: 200, value: [{ id: 'verse', name: 'Verse' }] }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition` && method === 'PUT') {
            stored = {
                ...stored,
                voice: body.voice,
                simliFaceId: body.simliFaceId === '' ? null : (body.simliFaceId ?? stored.simliFaceId),
                talkingAvatarId: body.talkingAvatarId === '' ? null : (body.talkingAvatarId ?? stored.talkingAvatarId),
            }
            return { status: 200, value: stored }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const loaded = await handleBotVoice(http, 'botVoice', { bot: ids.bot })
    assert.equal(loaded.inherited.speak, false)
    assert.equal(loaded.inherited.live, true)
    assert.equal(loaded.speak.voice, 'verse')
    assert.equal(loaded.options.speak.sources[0].model, 'tts-2')
    const voices = await handleBotVoice(http, 'listVoices', { model: 'tts-2', connectionId: ids.connection })
    assert.equal(voices[0].id, 'verse')
    stored = detail({ voice: { speak: { ...speakChoice, voice: 'alloy' }, live: null } })
    await assert.rejects(
        handleBotVoice(http, 'setBotVoice', {
            bot: ids.bot,
            speak: liveChoice,
            previous: { speak: speakChoice, live: null },
        }),
        StaleDefinition,
    )
    assert.equal(
        http.calls.some((call) => call.method === 'PUT'),
        false,
    )
})

test('the transport saves speak and live overrides without rewriting the rest of the bot', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let stored = detail({
        voice: null,
        instructions: 'Be brief.',
        simliFaceId: ids.face,
        avatar: { emoji: 'S', fileId: null, sheetFileId: null, sheet: null, liveFace: true },
    })
    const writes = []
    const request = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        const path = parsed.pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/voice/options`) return Response.json(options())
        if (path === `/api/spaces/${ids.space}/voice/voices`) {
            assert.equal(parsed.searchParams.get('model'), 'tts-2')
            assert.equal(parsed.searchParams.get('connectionId'), ids.connection)
            return Response.json([{ id: 'verse', name: 'Verse' }])
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            if (init.method === 'PUT') {
                const body = JSON.parse(init.body)
                writes.push(body)
                stored = {
                    ...stored,
                    voice: body.voice,
                    instructions: body.instructions ?? stored.instructions,
                    simliFaceId: body.simliFaceId ?? stored.simliFaceId,
                }
            }
            return Response.json(stored)
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const loaded = await request('botVoice', scope)
    assert.equal(loaded.inherited.speak, true)
    assert.equal(loaded.options.live.selected.model, 'realtime-2')
    const listed = await request('listVoices', { ...scope, model: 'tts-2', connectionId: ids.connection })
    assert.equal(listed[0].name, 'Verse')
    const spoken = await request('setBotVoice', { ...scope, speak: speakChoice, previous: { speak: null, live: null } })
    assert.equal(spoken.speak.model, 'tts-2')
    assert.equal(spoken.inherited.live, true)
    const both = await request('setBotVoice', { ...scope, live: liveChoice })
    assert.equal(both.live.voice, 'ash')
    const resetSpeak = await request('resetBotVoice', { ...scope, slot: 'speak' })
    assert.equal(resetSpeak.speak, null)
    assert.equal(resetSpeak.live.model, 'realtime-2')
    const inherited = await request('resetBotVoice', scope)
    assert.equal(inherited.inherited.speak, true)
    assert.equal(inherited.inherited.live, true)
    assert.equal(stored.instructions, 'Be brief.')
    assert.equal(stored.simliFaceId, ids.face)
    assert.equal(writes.length, 4)
    for (const body of writes) {
        kept(body)
        assert.equal(body.simliFaceId, null)
        assert.equal(body.talkingAvatarId, null)
    }
    assert.deepEqual(writes.at(-1).voice, { speak: null, live: null })
})

test('live avatar writes are supported on v1 and keep voice and other fields', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let stored = detail({
        voice: { speak: speakChoice, live: null },
        talkingAvatarId: 'ava4',
        avatar: { emoji: null, fileId: null, sheetFileId: null, sheet: null, liveFace: true },
    })
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/voice/simli`) return Response.json({ available: true, connected: true })
        if (path === `/api/spaces/${ids.space}/voice/talking-avatar`) {
            return Response.json({ available: true, connected: false })
        }
        if (path === `/api/spaces/${ids.space}/voice/simli/faces`) {
            return Response.json([{ id: ids.face, name: 'Fixture face' }])
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            if (init.method === 'PUT') {
                const body = JSON.parse(init.body)
                writes.push(body)
                stored = {
                    ...stored,
                    voice: body.voice ?? stored.voice,
                    simliFaceId: body.simliFaceId === '' ? null : (body.simliFaceId ?? stored.simliFaceId),
                    talkingAvatarId: body.talkingAvatarId === '' ? null : (body.talkingAvatarId ?? stored.talkingAvatarId),
                    avatar: {
                        ...stored.avatar,
                        liveFace: Boolean(
                            (body.simliFaceId === '' ? null : (body.simliFaceId ?? stored.simliFaceId)) ||
                                (body.talkingAvatarId === '' ? null : (body.talkingAvatarId ?? stored.talkingAvatarId)),
                        ),
                    },
                }
            }
            return Response.json(stored)
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const loaded = await request('botAvatar', scope)
    assert.equal(loaded.provider, 'talking')
    assert.equal(loaded.talkingAvatarId, 'ava4')
    assert.equal(loaded.simli.connected, true)
    assert.equal(loaded.talkingAvatar.connected, false)
    assert.equal('apiKey' in loaded.simli, false)
    const faces = await request('listSimliFaces', scope)
    assert.equal(faces[0].name, 'Fixture face')
    const simli = await request('setBotAvatar', {
        ...scope,
        provider: 'simli',
        simliFaceId: ids.face,
        previous: { simliFaceId: null, talkingAvatarId: 'ava4' },
    })
    assert.equal(simli.provider, 'simli')
    assert.equal(simli.simliFaceId, ids.face)
    assert.equal(simli.talkingAvatarId, null)
    assert.equal(simli.liveFace, true)
    const cleared = await request('setBotAvatar', { ...scope, provider: 'none' })
    assert.equal(cleared.provider, null)
    assert.equal(cleared.liveFace, false)
    assert.equal(stored.voice.speak.voice, 'verse')
    for (const body of writes) {
        kept(body)
        assert.equal(body.voice, null)
    }
    assert.equal(writes[0].simliFaceId, ids.face)
    assert.equal(writes[0].talkingAvatarId, '')
    assert.equal(writes[1].simliFaceId, '')
    assert.equal(writes[1].talkingAvatarId, null)
})

test('the existing definition save already writes live avatar IDs', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let stored = detail()
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bot-defaults`) {
            return Response.json({
                defaults: {
                    modelConnectionId: ids.connection,
                    model: 'night-planner',
                    memoryEnabled: false,
                    memoryChangeable: true,
                    voice: null,
                    sandboxPolicy: 'none',
                    sandboxNetwork: 'off',
                    sandboxDesktop: false,
                    sandboxChangeable: true,
                    maxSteps: null,
                    maxTokens: null,
                    maxDelegations: null,
                    limitsChangeable: true,
                },
            })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            if (init.method === 'PUT') {
                const body = JSON.parse(init.body)
                writes.push(body)
                stored = {
                    ...stored,
                    simliFaceId: body.simliFaceId === '' ? null : (body.simliFaceId ?? stored.simliFaceId),
                    talkingAvatarId: body.talkingAvatarId === '' ? null : (body.talkingAvatarId ?? stored.talkingAvatarId),
                    avatar: {
                        ...stored.avatar,
                        liveFace: Boolean(
                            (body.simliFaceId === '' ? null : (body.simliFaceId ?? stored.simliFaceId)) ||
                                (body.talkingAvatarId === '' ? null : (body.talkingAvatarId ?? stored.talkingAvatarId)),
                        ),
                    },
                }
            }
            return Response.json(stored)
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const loaded = await request('definition', scope)
    const saved = await request('updateBot', {
        ...scope,
        saved: loaded.saved,
        talkingAvatarId: 'ava4',
    })
    assert.equal(saved.talkingAvatarId, 'ava4')
    assert.equal(saved.liveFace, true)
    assert.equal(writes[0].talkingAvatarId, 'ava4')
    assert.equal(writes[0].voice, null)
    assert.equal(writes[0].instructions, null)
    const cleared = await request('updateBot', {
        ...scope,
        saved: saved.saved,
        talkingAvatarId: '',
    })
    assert.equal(cleared.talkingAvatarId, null)
    assert.equal(writes[1].talkingAvatarId, '')
})

test('member refusals stay 403, policy refusals keep the sentence, and another space never receives the write', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            if (init.method === 'PUT') writes.push(path)
            return problem(403, 'Owners and admins of this space change a bot.')
        }
        if (path === `/api/spaces/${ids.space}/voice/options`) return Response.json(options())
        if (path === `/api/spaces/${ids.space}/voice/voices`) return Response.json([{ id: 'verse', name: 'Verse' }])
        if (path === `/api/spaces/${ids.space}/voice/simli` || path === `/api/spaces/${ids.space}/voice/talking-avatar`) {
            return problem(403, 'Owners and admins of this space change live avatars.')
        }
        if (path === `/api/spaces/${ids.space}/voice/simli/faces`) {
            return problem(400, 'Live avatars are disabled on this server.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('botVoice', scope), (error) => error instanceof ApiError && error.status === 403)
    const voices = await request('listVoices', { ...scope, model: 'tts-2', connectionId: ids.connection })
    assert.equal(voices[0].id, 'verse')
    await assert.rejects(request('setBotVoice', { ...scope, speak: speakChoice }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        return true
    })
    await assert.rejects(request('botAvatar', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(request('listSimliFaces', scope), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        assert.match(error.message, /Live avatars are disabled/)
        return true
    })
    await assert.rejects(request('botVoice', { ...scope, space: 'outside' }), /another space/)
    assert.equal(writes.length, 0)
})

test('a session change drops an in-flight bot voice read', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const other = { account: 'owner@example.com', space: ids.otherSpace, bot: ids.bot }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            await held
            return Response.json(detail())
        }
        if (path === `/api/spaces/${ids.space}/voice/options`) return Response.json(options())
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/definition`) {
            return Response.json(detail({ voice: { speak: speakChoice, live: null } }))
        }
        if (path === `/api/spaces/${ids.otherSpace}/voice/options`) return Response.json(options())
        throw new Error(`unexpected ${path}`)
    })
    const pending = request('botVoice', scope)
    const switched = request('botVoice', other)
    release()
    await assert.rejects(pending, /session changed/)
    const loaded = await switched
    assert.equal(loaded.speak.voice, 'verse')
})

test('unreadable answers fail closed and samples stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/definition')) return { status: 200, value: { id: ids.bot } }
        if (path.endsWith('/voice/options')) return { status: 200, value: { listen: [] } }
        if (path.includes('/voice/voices')) return { status: 200, value: { id: 'verse' } }
        if (path.endsWith('/voice/simli')) return { status: 200, value: { available: true, connected: true, apiKey: 'nope' } }
        if (path.endsWith('/voice/talking-avatar')) return { status: 200, value: { available: true, connected: false } }
        if (path.endsWith('/faces')) return { status: 200, value: [{ id: 'nope', name: 'Face' }] }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleBotVoice(http, 'botVoice', { bot: ids.bot }), DefinitionProblem)
    await assert.rejects(handleBotVoice(http, 'listVoices', { model: 'tts-2' }), DefinitionProblem)
    await assert.rejects(handleBotVoice(http, 'botAvatar', { bot: ids.bot }), DefinitionProblem)
    await assert.rejects(handleBotVoice(http, 'listSimliFaces', {}), DefinitionProblem)
    await assert.rejects(handleBotVoice(http, 'speakSample'), /no HTTP mapping/)
    await assert.rejects(handleBotVoice(http, 'saveSimliKey'), /no HTTP mapping/)
})
