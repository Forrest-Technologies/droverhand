import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { StaleDefinition } from '../src/botDefinition.ts'
import {
    BotPictureOptionsProblem,
    canGenerateBotPictures,
    decodeBase64Strict,
    defaultPictureModel,
    defaultPictureOptionCount,
    generateBotPictureBody,
    maxGeneratedPictureOptions,
    maxOfferResponseBytes,
    maxPictureDescriptionLength,
    readBotPictureOffer,
    readGeneratedBotPictures,
} from '../src/botPictureOptions.ts'
import { botPictureOptionsActions } from '../src/botPictureOptionsHandlers.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'

const password = 'correct-horse-battery'
const space = '11111111-1111-4111-8111-111111111111'
const otherSpace = '44444444-4444-4444-8444-444444444444'
const bot = '22222222-2222-4222-8222-222222222222'
const otherBot = '77777777-7777-4777-8777-777777777777'
const fileId = '33333333-3333-4333-8333-333333333333'
const nextFile = '55555555-5555-4555-8555-555555555555'
const connection = '66666666-6666-4666-8666-666666666666'
const secondConnection = '88888888-8888-4888-8888-888888888888'

const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: otherSpace, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

// Two distinct valid 1x1 PNGs so tests can tell Option 1 and Option 2 apart byte-for-byte.
const pngOneBase64 =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
const pngTwoBase64 =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
const pngOne = Uint8Array.from(Buffer.from(pngOneBase64, 'base64'))
const pngTwo = Uint8Array.from(Buffer.from(pngTwoBase64, 'base64'))
const gifBase64 = Buffer.from([0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00]).toString('base64')
const htmlBase64 = Buffer.from('<html><body>nope</body></html>').toString('base64')

function hugeDimensionPngBase64() {
    // Valid PNG signature + IHDR claiming 8000x8000 = 64,000,000 pixels (> 32,000,000 cap).
    const bytes = new Uint8Array(24)
    bytes.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0)
    bytes.set([0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52], 8)
    bytes.set([0x00, 0x00, 0x1f, 0x40], 16)
    bytes.set([0x00, 0x00, 0x1f, 0x40], 20)
    return Buffer.from(bytes).toString('base64')
}

function sampleOffer(overrides = {}) {
    return {
        generationAllowed: true,
        hasImageModel: true,
        maxOptions: 4,
        maxFileBytes: 1024 * 1024,
        imageModels: [
            {
                connectionId: secondConnection,
                model: 'dall-e-3',
                displayName: 'DALL-E 3',
                connectionName: 'Fallback OpenAI',
                keepsPicture: false,
            },
            {
                connectionId: connection,
                model: 'gpt-image-1',
                displayName: 'GPT Image 1',
                connectionName: 'Primary OpenAI',
                keepsPicture: true,
            },
        ],
        providers: [{ kind: 'openai', displayName: 'OpenAI' }],
        ...overrides,
    }
}

function detail(overrides = {}) {
    return {
        id: bot,
        name: 'Scout',
        handle: 'scout',
        handleChosen: false,
        avatar: { emoji: null, fileId, sheetFileId: null, sheet: null, liveFace: false },
        descriptionForBots: 'Watches the ridge',
        instructions: 'Be brief.',
        modelConnectionId: connection,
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

function defaults() {
    return {
        defaults: {
            modelConnectionId: connection,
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
        openNetworkAllowed: false,
        desktopAllowed: false,
    }
}

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function raw(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => resolve(Buffer.concat(chunks)))
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', headers = {} } = {}) {
    res.writeHead(status, { 'content-type': type, ...headers })
    if (status === 204) {
        res.end()
        return
    }
    res.end(typeof value === 'string' || Buffer.isBuffer(value) || value instanceof Uint8Array ? value : JSON.stringify(value))
}

function lookServer(state = {}) {
    const seen = []
    return listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const body = req.method === 'GET' || req.method === 'HEAD' ? Buffer.alloc(0) : await raw(req)
        const record = { method: req.method, path: url.pathname + url.search, headers: req.headers, body }
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user, { headers: { 'set-cookie': 'Session=signed; Path=/' } })
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            send(res, 200, user)
            return
        }
        const browserAuth = state.mode === 'browser'
        if (!browserAuth && req.headers.authorization !== 'Bearer access-1') {
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        if (browserAuth && req.method !== 'GET' && req.method !== 'HEAD' && req.headers['x-xsrf-token'] !== 'anti') {
            send(res, 400, { title: 'Missing antiforgery token.' }, { type: 'application/problem+json' })
            return
        }
        seen.push(record)
        if (state.onRequest) {
            const handled = await state.onRequest(req, res, url, body)
            if (handled) return
        }
        if (url.pathname === `/api/spaces/${space}/bots` || url.pathname === `/api/spaces/${otherSpace}/bots`) {
            send(res, 200, [])
            return
        }
        if (url.pathname === `/api/spaces/${space}/bot-defaults`) {
            send(res, 200, defaults())
            return
        }
        const optionsMatch = url.pathname.match(new RegExp(`^/api/spaces/${space}/bots/([0-9a-f-]{36})/look/options$`))
        if (optionsMatch && req.method === 'GET') {
            if (state.optionsStatus) {
                send(
                    res,
                    state.optionsStatus,
                    { title: state.optionsTitle ?? 'Refused.' },
                    { type: 'application/problem+json' },
                )
                return
            }
            send(res, 200, state.offer ?? sampleOffer())
            return
        }
        const generateMatch = url.pathname.match(new RegExp(`^/api/spaces/${space}/bots/([0-9a-f-]{36})/look/generate$`))
        if (generateMatch && req.method === 'POST') {
            const payload = JSON.parse(body.toString() || '{}')
            state.generateBodies = [...(state.generateBodies ?? []), { botId: generateMatch[1], payload }]
            if (state.generateStatus) {
                send(
                    res,
                    state.generateStatus,
                    { title: state.generateTitle ?? 'The image provider could not generate a picture.' },
                    { type: 'application/problem+json' },
                )
                return
            }
            const generated =
                state.generated?.(payload, generateMatch[1]) ?? {
                    options: [
                        { name: 'Option 1 of 2', mediaType: 'image/png', data: pngOneBase64, note: null },
                        { name: 'Option 2 of 2', mediaType: 'image/png', data: pngTwoBase64, note: 'Warm light' },
                    ].slice(0, payload.count),
                }
            send(res, 200, generated)
            return
        }
        const defMatch = url.pathname.match(new RegExp(`^/api/spaces/${space}/bots/([0-9a-f-]{36})/definition$`))
        if (defMatch) {
            const targetBot = defMatch[1]
            if (req.method === 'PUT') {
                const payload = JSON.parse(body.toString() || '{}')
                if (state.failPut) {
                    send(
                        res,
                        409,
                        { title: 'This bot changed somewhere else. Reload it before saving.' },
                        { type: 'application/problem+json' },
                    )
                    return
                }
                state.writes = [...(state.writes ?? []), { botId: targetBot, payload }]
                const current = state.details?.[targetBot] ?? detail({ id: targetBot })
                const nextAvatar = {
                    ...current.avatar,
                    ...(payload.avatar && 'fileId' in payload.avatar ? { fileId: payload.avatar.fileId } : {}),
                    ...(payload.avatar && 'emoji' in payload.avatar ? { emoji: payload.avatar.emoji } : {}),
                }
                const updated = { ...current, avatar: nextAvatar }
                state.details = { ...(state.details ?? {}), [targetBot]: updated }
                send(res, 200, updated)
                return
            }
            send(res, 200, state.details?.[targetBot] ?? detail({ id: targetBot }))
            return
        }
        const uploadMatch = url.pathname.match(new RegExp(`^/api/spaces/${space}/bots/([0-9a-f-]{36})/look/picture$`))
        if (uploadMatch && req.method === 'POST') {
            state.uploads = [...(state.uploads ?? []), { botId: uploadMatch[1], bytes: Uint8Array.from(body) }]
            send(res, 201, {
                id: nextFile,
                name: 'bot-picture.png',
                contentType: 'image/png',
                kind: 'image',
                size: body.length,
            })
            return
        }
        const deleteMatch = url.pathname.match(
            new RegExp(`^/api/spaces/${space}/bots/([0-9a-f-]{36})/look/files/${nextFile}$`),
        )
        if (deleteMatch && req.method === 'DELETE') {
            state.rollbacks = (state.rollbacks ?? 0) + 1
            send(res, 204, '')
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    }).then((server) => ({ ...server, seen, state }))
}

async function signedIn(server, options = {}) {
    const mode = options.mode ?? 'device'
    const request = createApiTransport({
        mode,
        store: mode === 'device' ? memoryStore() : undefined,
        readAntiforgery: mode === 'browser' ? () => 'anti' : undefined,
        pageOrigin: mode === 'browser' ? server.origin : undefined,
        timeoutMs: options.timeoutMs,
    })
    await request('login', { address: server.origin, email: user.email, password })
    return request
}

test('the bot picture option actions match the v1 OpenAPI contract and are registered', async () => {
    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const optionsOp = contract.paths['/api/spaces/{spaceId}/bots/{botId}/look/options']?.get
    const generateOp = contract.paths['/api/spaces/{spaceId}/bots/{botId}/look/generate']?.post
    assert.equal(optionsOp?.operationId, 'GetBotLookOptions')
    assert.equal(generateOp?.operationId, 'GenerateBotLookOptions')

    const offerSchema = contract.components.schemas.BotLookOffer
    const generateSchema = contract.components.schemas.GenerateBotLookRequest
    const generatedSchema = contract.components.schemas.GeneratedBotLookOptions
    assert.deepEqual(Object.keys(sampleOffer()).sort(), Object.keys(offerSchema.properties).sort())
    assert.deepEqual(
        Object.keys(
            generateBotPictureBody({
                description: 'Copper owl',
                count: 2,
                connectionId: connection,
                model: 'gpt-image-1',
                transparentBackground: true,
            }),
        ).sort(),
        Object.keys(generateSchema.properties).sort(),
    )
    assert.deepEqual(generatedSchema.required, ['options'])
    for (const action of botPictureOptionsActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }
})

test('pure offer, request, and generated picture validators enforce bounds and image integrity', () => {
    const offer = readBotPictureOffer({
        generationAllowed: true,
        hasImageModel: true,
        maxOptions: '4',
        maxFileBytes: '1048576',
        imageModels: [
            {
                connectionId: secondConnection,
                model: 'dall-e-3',
                displayName: 'DALL-E 3',
                connectionName: 'Fallback',
            },
            {
                connectionId: connection,
                model: 'gpt-image-1',
                displayName: 'GPT Image 1',
                connectionName: 'Primary',
                keepsPicture: true,
            },
        ],
    })
    assert.equal(offer.maxOptions, 4)
    assert.equal(offer.maxFileBytes, 1048576)
    assert.equal(offer.imageModels[0].keepsPicture, false)
    assert.equal(offer.providers.length, 0)
    assert.equal(canGenerateBotPictures(offer), true)
    assert.equal(defaultPictureOptionCount(offer), 4)
    assert.equal(defaultPictureModel(offer)?.model, 'gpt-image-1')

    const unlimited = readBotPictureOffer(sampleOffer({ maxOptions: 2147483647 }))
    assert.equal(defaultPictureOptionCount(unlimited), 4)
    assert.throws(
        () => generateBotPictureBody({ description: 'Owl', count: maxGeneratedPictureOptions + 1 }, unlimited),
        BotPictureOptionsProblem,
    )

    assert.throws(() => generateBotPictureBody({ description: '   ', count: 1 }, offer), BotPictureOptionsProblem)
    assert.throws(
        () => generateBotPictureBody({ description: 'x'.repeat(maxPictureDescriptionLength + 1), count: 1 }, offer),
        BotPictureOptionsProblem,
    )
    for (const badCount of [0, -1, 1.5, '2', true, 5]) {
        assert.throws(() => generateBotPictureBody({ description: 'Owl', count: badCount }, offer), BotPictureOptionsProblem)
    }
    assert.throws(
        () => generateBotPictureBody({ description: 'Owl', count: 1, connectionId: 'not-a-uuid' }, offer),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () => generateBotPictureBody({ description: 'Owl', count: 1, model: 'missing-model' }, offer),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () => generateBotPictureBody({ description: 'Owl', count: 1, transparentBackground: 'yes' }, offer),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () => generateBotPictureBody({ description: 'Owl', count: 1 }, sampleOffer({ generationAllowed: false })),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () => generateBotPictureBody({ description: 'Owl', count: 1 }, sampleOffer({ hasImageModel: false, imageModels: [] })),
        BotPictureOptionsProblem,
    )

    assert.throws(() => decodeBase64Strict('not!base64==', 1024), BotPictureOptionsProblem)
    assert.throws(() => decodeBase64Strict('A===', 1024), BotPictureOptionsProblem)
    assert.throws(() => decodeBase64Strict('AB==', 1024), BotPictureOptionsProblem)
    assert.throws(() => decodeBase64Strict(pngOneBase64, 8), BotPictureOptionsProblem)

    const decoded = readGeneratedBotPictures(
        {
            options: [{ name: 'Option 1 of 1', mediaType: 'image/png', data: pngOneBase64, note: null }],
        },
        { maxCount: 1, maxOptionBytes: 1024 },
    )
    assert.equal(decoded.length, 1)
    assert.deepEqual(decoded[0].picture.bytes, pngOne)
    assert.equal(decoded[0].uri.startsWith('data:image/png;base64,'), true)

    assert.throws(
        () => readGeneratedBotPictures({ options: [] }, { maxCount: 2, maxOptionBytes: 1024 }),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () =>
            readGeneratedBotPictures(
                {
                    options: [
                        { name: 'Option 1 of 2', mediaType: 'image/png', data: pngOneBase64, note: null },
                        { name: 'Option 2 of 2', mediaType: 'image/png', data: pngTwoBase64, note: null },
                    ],
                },
                { maxCount: 1, maxOptionBytes: 1024 },
            ),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () =>
            readGeneratedBotPictures(
                { options: [{ name: 'Bad', mediaType: 'image/gif', data: gifBase64, note: null }] },
                { maxCount: 1, maxOptionBytes: 1024 },
            ),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () =>
            readGeneratedBotPictures(
                { options: [{ name: 'Bad', mediaType: 'image/png', data: htmlBase64, note: null }] },
                { maxCount: 1, maxOptionBytes: 1024 },
            ),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () =>
            readGeneratedBotPictures(
                { options: [{ name: 'Mismatch', mediaType: 'image/jpeg', data: pngOneBase64, note: null }] },
                { maxCount: 1, maxOptionBytes: 1024 },
            ),
        BotPictureOptionsProblem,
    )
    assert.throws(
        () =>
            readGeneratedBotPictures(
                { options: [{ name: 'Bomb', mediaType: 'image/png', data: hugeDimensionPngBase64(), note: null }] },
                { maxCount: 1, maxOptionBytes: 1024 },
            ),
        BotPictureOptionsProblem,
    )
})

test('generating options, switching choices, saving via upload, and rolling back failed saves reuse the portrait pipeline', async () => {
    const state = { details: { [bot]: detail() } }
    const server = await lookServer(state)
    const request = await signedIn(server)
    const scope = { account: user.email, space, bot }
    try {
        const offer = await request('botPictureOptions', scope)
        assert.equal(offer.generationAllowed, true)
        assert.equal(offer.imageModels.length, 2)

        const generated = await request('generateBotPictures', {
            ...scope,
            description: '  Copper owl in a wool cap  ',
            count: 2,
            connectionId: connection,
            model: 'gpt-image-1',
            transparentBackground: true,
        })
        assert.equal(generated.botId, bot)
        assert.equal(generated.options.length, 2)
        assert.equal(generated.options[0].width, 1)
        assert.equal(generated.options[1].note, 'Warm light')
        assert.deepEqual(state.generateBodies[0].payload, {
            description: 'Copper owl in a wool cap',
            count: 2,
            connectionId: connection,
            model: 'gpt-image-1',
            transparentBackground: true,
        })
        // Generation is transient: nothing uploaded or written yet.
        assert.equal(state.uploads, undefined)
        assert.equal(state.writes, undefined)

        // Switching between generated options before saving stays client-side.
        const firstChoice = await request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id })
        const secondChoice = await request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[1].id })
        assert.notEqual(firstChoice.uri, secondChoice.uri)
        assert.equal(state.uploads, undefined)

        // Failed definition write rolls back the unkept upload and preserves the generated options for retry.
        const loaded = await request('definition', scope)
        state.failPut = true
        await assert.rejects(
            request('updateBot', {
                ...scope,
                saved: loaded.saved,
                portrait: secondChoice.uri,
                previousFile: fileId,
            }),
            (error) => error instanceof ApiError && error.status === 409,
        )
        assert.equal(state.uploads.length, 1)
        assert.deepEqual(state.uploads[0].bytes, pngTwo)
        assert.equal(state.rollbacks, 1)
        assert.equal(state.writes, undefined)

        // User can switch back to Option 1 from the preserved batch and save cleanly.
        state.failPut = false
        const switchedBack = await request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id })
        const updated = await request('updateBot', {
            ...scope,
            saved: loaded.saved,
            portrait: switchedBack.uri,
            previousFile: fileId,
        })
        assert.equal(updated.fileId, nextFile)
        assert.equal(state.uploads.length, 2)
        assert.deepEqual(state.uploads[1].bytes, pngOne)
        assert.equal(state.writes[0].payload.avatar.fileId, nextFile)

        // After a successful portrait save, the transient generated batch is cleared.
        await assert.rejects(
            request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id }),
            BotPictureOptionsProblem,
        )
    } finally {
        await server.close()
    }
})

test('stale previousFile refuses before upload and generated options stay pinned to their bot', async () => {
    const state = {
        details: {
            [bot]: detail(),
            [otherBot]: detail({ id: otherBot, avatar: { emoji: null, fileId: null, sheetFileId: null, sheet: null, liveFace: false } }),
        },
    }
    const server = await lookServer(state)
    const request = await signedIn(server)
    const scope = { account: user.email, space, bot }
    try {
        const generated = await request('generateBotPictures', { ...scope, description: 'Owl', count: 1 })
        // Cannot select Bot A's generated option for Bot B.
        await assert.rejects(
            request('chooseGeneratedPortrait', { account: user.email, space, bot: otherBot, optionId: generated.options[0].id }),
            BotPictureOptionsProblem,
        )

        const chosen = await request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id })
        // Cannot save Bot A's staged generated portrait onto Bot B.
        const otherDef = await request('definition', { account: user.email, space, bot: otherBot })
        await assert.rejects(
            request('updateBot', {
                account: user.email,
                space,
                bot: otherBot,
                saved: otherDef.saved,
                portrait: chosen.uri,
            }),
            /Choose a picture first/,
        )
        assert.equal(state.uploads, undefined)

        // Stale previousFile stops before uploading any picture bytes.
        const loaded = await request('definition', scope)
        state.details[bot] = detail({ avatar: { emoji: null, fileId: '99999999-9999-4999-8999-999999999999', sheetFileId: null, sheet: null, liveFace: false } })
        await assert.rejects(
            request('updateBot', {
                ...scope,
                saved: loaded.saved,
                portrait: chosen.uri,
                previousFile: fileId,
            }),
            StaleDefinition,
        )
        assert.equal(state.uploads, undefined)

        // Regenerating replaces previous option IDs.
        const secondBatch = await request('generateBotPictures', { ...scope, description: 'Fox', count: 1 })
        await assert.rejects(
            request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id }),
            BotPictureOptionsProblem,
        )
        const nextChosen = await request('chooseGeneratedPortrait', { ...scope, optionId: secondBatch.options[0].id })
        assert.equal(nextChosen.uri.startsWith('data:image/png;base64,'), true)
    } finally {
        await server.close()
    }
})

test('permission and server refusals keep status, explain admin-only access, and revoke held options', async () => {
    const state = { details: { [bot]: detail() }, mode: 'browser' }
    const server = await lookServer(state)
    const request = await signedIn(server, { mode: 'browser' })
    const scope = { account: user.email, space, bot }
    try {
        const generated = await request('generateBotPictures', { ...scope, description: 'Owl', count: 1 })
        const chosen = await request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id })
        // Verify browser mode sent X-XSRF-TOKEN on POST and no Authorization header.
        const postCall = server.seen.find((call) => call.path.endsWith('/look/generate'))
        assert.equal(postCall.headers['x-xsrf-token'], 'anti')
        assert.equal(postCall.headers.authorization, undefined)

        // Losing admin role (403) translates cleanly and revokes held options and staged portrait for that bot.
        state.optionsStatus = 403
        state.optionsTitle = 'Forbidden'
        await assert.rejects(
            request('botPictureOptions', scope),
            (error) => error instanceof ApiError && error.status === 403 && /owners and admins/.test(error.message),
        )
        await assert.rejects(
            request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id }),
            BotPictureOptionsProblem,
        )
        const loaded = await request('definition', scope)
        await assert.rejects(
            request('updateBot', { ...scope, saved: loaded.saved, portrait: chosen.uri, previousFile: fileId }),
            /Choose a picture first/,
        )

        // 404 and 400 / 429 preserve status and clear messages.
        state.optionsStatus = 404
        await assert.rejects(
            request('botPictureOptions', scope),
            (error) => error instanceof ApiError && error.status === 404 && /not available/.test(error.message),
        )
        state.optionsStatus = undefined
        state.generateStatus = 400
        state.generateTitle = 'Check the picture description, option count and image generation policy.'
        await assert.rejects(
            request('generateBotPictures', { ...scope, description: 'Owl', count: 1 }),
            (error) => error instanceof ApiError && error.status === 400 && /image generation policy/.test(error.message),
        )
        state.generateStatus = 429
        state.generateTitle = 'Too many requests.'
        await assert.rejects(
            request('generateBotPictures', { ...scope, description: 'Owl', count: 1 }),
            (error) => error instanceof ApiError && error.status === 429 && /Too many requests/.test(error.message),
        )
    } finally {
        await server.close()
    }
})

test('size safeguards enforce narrowed maxFileBytes and reject oversized option or generate responses', async () => {
    const state = {
        offer: sampleOffer({ maxFileBytes: 32 }),
    }
    const server = await lookServer(state)
    const request = await signedIn(server)
    const scope = { account: user.email, space, bot }
    try {
        await request('botPictureOptions', scope)
        // pngOne is 68 bytes > offer.maxFileBytes (32), so it is rejected before staging.
        await assert.rejects(
            request('generateBotPictures', { ...scope, description: 'Owl', count: 1 }),
            (error) => error instanceof BotPictureOptionsProblem && /larger than/.test(error.message),
        )

        // Oversized GET /look/options response is rejected by byte cap.
        state.onRequest = (req, res, url) => {
            if (url.pathname.endsWith('/look/options')) {
                const padding = 'a'.repeat(maxOfferResponseBytes + 128)
                send(res, 200, JSON.stringify({ ...sampleOffer(), extra: padding }))
                return true
            }
            if (url.pathname.endsWith('/look/generate')) {
                // Streamed chunked response exceeding response limit (no Content-Length header).
                res.writeHead(200, { 'content-type': 'application/json' })
                const chunk = 'x'.repeat(16 * 1024)
                for (let i = 0; i < 6; i += 1) res.write(chunk)
                res.end()
                return true
            }
            return false
        }
        await assert.rejects(request('botPictureOptions', scope), BotPictureOptionsProblem)
        await assert.rejects(
            request('generateBotPictures', { ...scope, description: 'Owl', count: 1 }),
            (error) => error instanceof BotPictureOptionsProblem && /larger than/.test(error.message),
        )
    } finally {
        await server.close()
    }
})

test('stale-space requests send nothing, never switch back, and space switches abort and invalidate options', async () => {
    let release
    let arrived
    const wait = new Promise((resolve) => {
        release = resolve
    })
    const reached = new Promise((resolve) => {
        arrived = resolve
    })
    let holdGenerate = false
    const state = {
        onRequest: async (req, res, url) => {
            if (holdGenerate && url.pathname.endsWith('/look/generate')) {
                arrived()
                await wait
                if (!res.writableEnded) {
                    send(res, 200, {
                        options: [{ name: 'Option 1 of 1', mediaType: 'image/png', data: pngOneBase64, note: null }],
                    })
                }
                return true
            }
            return false
        },
    }
    const server = await lookServer(state)
    const request = await signedIn(server)
    const scope = { account: user.email, space, bot }
    try {
        // Generate options in space A, then switch workspace to space B.
        const generated = await request('generateBotPictures', { ...scope, description: 'Owl', count: 1 })
        const chosen = await request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id })
        await request('bots', { account: user.email, space: otherSpace })

        // Every stale-space picture action refuses immediately, hits no network, and keeps space B active.
        const before = server.seen.length
        await assert.rejects(request('botPictureOptions', scope), /another space/)
        await assert.rejects(request('generateBotPictures', { ...scope, description: 'Owl', count: 1 }), /another space/)
        await assert.rejects(
            request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id }),
            /another space/,
        )
        await assert.rejects(
            request('botPictureOptions', { account: 'other@example.com', space: otherSpace, bot }),
            /another account/,
        )
        assert.equal(server.seen.length, before)

        // Switching back to space A still cannot reuse options or staged URI from before the switch.
        await request('bots', { account: user.email, space })
        await assert.rejects(
            request('chooseGeneratedPortrait', { ...scope, optionId: generated.options[0].id }),
            BotPictureOptionsProblem,
        )
        const loaded = await request('definition', scope)
        await assert.rejects(
            request('updateBot', { ...scope, saved: loaded.saved, portrait: chosen.uri, previousFile: fileId }),
            /Choose a picture first/,
        )

        // Switching spaces while generateBotPictures is in flight aborts and rejects with session changed.
        holdGenerate = true
        const pending = request('generateBotPictures', { ...scope, description: 'In flight', count: 1 })
        await reached
        const switched = request('bots', { account: user.email, space: otherSpace })
        release()
        await assert.rejects(pending, /session changed/)
        await switched
    } finally {
        await server.close()
    }
})

test('a slower overlapping generate request cannot overwrite a newer batch and timeouts report cleanly', async () => {
    let releaseFirst
    let arrivedFirst
    const waitFirst = new Promise((resolve) => {
        releaseFirst = resolve
    })
    const reachedFirst = new Promise((resolve) => {
        arrivedFirst = resolve
    })
    let calls = 0
    const state = {
        onRequest: async (req, res, url) => {
            if (!url.pathname.endsWith('/look/generate')) return false
            calls += 1
            if (calls === 1) {
                arrivedFirst()
                await waitFirst
                send(res, 200, {
                    options: [{ name: 'Stale', mediaType: 'image/png', data: pngOneBase64, note: null }],
                })
                return true
            }
            if (calls === 2) {
                send(res, 200, {
                    options: [{ name: 'Fresh', mediaType: 'image/png', data: pngTwoBase64, note: null }],
                })
                return true
            }
            // Third call intentionally hangs so timeout fires.
            await new Promise(() => {})
            return true
        },
    }
    const server = await lookServer(state)
    const request = await signedIn(server, { timeoutMs: 250 })
    const scope = { account: user.email, space, bot }
    try {
        const first = request('generateBotPictures', { ...scope, description: 'First', count: 1 })
        await reachedFirst
        const second = await request('generateBotPictures', { ...scope, description: 'Second', count: 1 })
        assert.equal(second.options[0].name, 'Fresh')
        releaseFirst()
        await assert.rejects(first, /newer picture request/)
        // The newer batch stays selectable and yields pngTwo.
        const chosen = await request('chooseGeneratedPortrait', { ...scope, optionId: second.options[0].id })
        assert.equal(chosen.uri, `data:image/png;base64,${pngTwoBase64}`)

        // Timeout reports ApiError(0, 'The request ran out of time.').
        await assert.rejects(
            request('generateBotPictures', { ...scope, description: 'Slow', count: 1 }),
            (error) => error instanceof ApiError && error.status === 0 && /ran out of time/.test(error.message),
        )
    } finally {
        await server.close()
    }
})

test('closing the generator aborts the request and leaves the prior choices intact', async () => {
    const started = Promise.withResolvers()
    const release = Promise.withResolvers()
    const server = await lookServer({
        async onRequest(req, res, url) {
            if (!url.pathname.endsWith('/look/generate')) return false
            if (!this.generateBodies?.length) return false
            started.resolve()
            await release.promise
            return false
        },
    })
    const request = await signedIn(server)
    const scope = { account: user.email, space, bot }
    const controller = new AbortController()
    try {
        const prior = await request('generateBotPictures', { ...scope, description: 'Pine', count: 1 })
        const pending = request('generateBotPictures', {
            ...scope, description: 'Birch', count: 1, signal: controller.signal,
        })
        await started.promise
        controller.abort()
        await assert.rejects(pending, { name: 'AbortError' })
        await assert.rejects(request('botPictureOptions', { ...scope, signal: controller.signal }), { name: 'AbortError' })
        const chosen = await request('chooseGeneratedPortrait', { ...scope, optionId: prior.options[0].id })
        assert.equal(chosen.uri, prior.options[0].uri)
    } finally {
        release.resolve()
        await server.close()
    }
})
