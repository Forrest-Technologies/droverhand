import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import {
    CatalogSettingsProblem,
    StaleModelCatalogSettings,
    readModelCatalogEntry,
    readSpaceModelChoices,
} from '../src/catalogSettings.ts'
import {
    catalogSettingsActions,
    catalogSettingsAdminActions,
    handleCatalogSettings,
} from '../src/catalogSettingsHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    connection: '22222222-2222-4222-8222-222222222222',
    otherConnection: '33333333-3333-4333-8333-333333333333',
}
const scope = { account: 'owner@example.com', space: ids.space }
const otherScope = { account: 'owner@example.com', space: ids.otherSpace }
const routedModel = 'openai/gpt-4o:2026@preview?tier=1'
const baseSpace = `/api/spaces/${ids.space}`
const baseConnection = `${baseSpace}/model-connections/${ids.connection}`

function catalogEntry(overrides = {}) {
    return {
        model: routedModel,
        displayName: 'GPT-4o Preview',
        capabilities: {
            contextSize: 128000,
            maxOutputSize: 16384,
            toolCalling: true,
            streaming: true,
            vision: true,
            visionSetByOperator: true,
            reasoning: true,
            reasoningEfforts: ['low', 'high'],
            structuredOutput: true,
            webSearch: false,
            imageGeneration: false,
            embeddings: false,
            speechToText: false,
            textToSpeech: true,
            realtimeVoice: false,
            voiceSetByOperator: true,
            pdfInput: false,
            ...(overrides.capabilities ?? {}),
        },
        price: {
            inputPerMillion: 2.5,
            outputPerMillion: 10,
            cachedInputPerMillion: 1.25,
            currency: 'USD',
            ...(overrides.price ?? {}),
        },
        privacyMode: 'private',
        traits: ['default'],
        state: 'available',
        lastSeenAt: '2026-12-19T12:00:00Z',
        operatorSet: ['contextSize', 'vision', 'inputPerMillion'],
        ...overrides,
        ...(overrides.capabilities
            ? {
                  capabilities: {
                      contextSize: 128000,
                      maxOutputSize: 16384,
                      toolCalling: true,
                      streaming: true,
                      vision: true,
                      visionSetByOperator: true,
                      reasoning: true,
                      reasoningEfforts: ['low', 'high'],
                      structuredOutput: true,
                      webSearch: false,
                      imageGeneration: false,
                      embeddings: false,
                      speechToText: false,
                      textToSpeech: true,
                      realtimeVoice: false,
                      voiceSetByOperator: true,
                      pdfInput: false,
                      ...overrides.capabilities,
                  },
              }
            : {}),
        ...(overrides.price
            ? {
                  price: {
                      inputPerMillion: 2.5,
                      outputPerMillion: 10,
                      cachedInputPerMillion: 1.25,
                      currency: 'USD',
                      ...overrides.price,
                  },
              }
            : {}),
    }
}

function spaceChoicesPayload(overrides = {}) {
    return {
        models: [
            {
                model: routedModel,
                name: 'GPT-4o Preview',
                connectionId: ids.connection,
                provider: 'OpenRouter',
                kindName: 'Compatible endpoint',
                reasoningEfforts: ['low', 'high'],
                webSearch: false,
                favorite: true,
            },
        ],
        unavailable: [
            {
                connectionId: ids.otherConnection,
                name: 'ChatGPT Plan',
                kindName: 'ChatGPT plan',
                problem: 'Sign in to ChatGPT Plan before using its models.',
                action: 'sign-in',
            },
        ],
        ...overrides,
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(routes, options = {}) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'anti-token',
        ...options,
        async fetch(url, init) {
            const parsed = new URL(url)
            const path = parsed.pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner-1',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Alpha', slug: 'alpha', kind: 'team', role: 'owner' },
                        { id: ids.otherSpace, name: 'Beta', slug: 'beta', kind: 'team', role: 'owner' },
                    ],
                })
            }
            if (path === '/api/sign-out') return new Response(null, { status: 204 })
            const key = `${init.method} ${path}${parsed.search}`
            const body = init.body === undefined ? undefined : JSON.parse(init.body)
            calls.push({ method: init.method, path, search: parsed.search, key, body, headers: init.headers })
            const handler = routes[key] ?? routes[`${init.method} ${path}`]
            if (!handler) throw new Error(`unexpected ${key}`)
            return handler({ url: parsed, init, body, calls })
        },
    })
    await request('login', {
        address: 'https://example.com',
        email: 'owner@example.com',
        password: 'correct-horse-battery',
    })
    return { request, calls }
}

test('all six models.catalog-settings actions are registered and match OpenAPI v1 routes and schemas', async () => {
    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const expectedOps = [
        'ListSpaceModels',
        'SetModelFavorite',
        'SetModelSettings',
        'ClearModelSettings',
        'SetModelVision',
        'SetModelVoice',
    ]
    const opRoutes = Object.entries(contract.paths)
        .flatMap(([path, methods]) =>
            Object.entries(methods)
                .filter(([, op]) => expectedOps.includes(op.operationId))
                .map(([method, op]) => ({
                    operationId: op.operationId,
                    route: `${method.toUpperCase()} ${path.replace('{spaceId}', ids.space).replace('{connectionId}', ids.connection)}`,
                })),
        )
        .sort((a, b) => a.operationId.localeCompare(b.operationId))
    assert.deepEqual(
        opRoutes.map((item) => item.operationId),
        [...expectedOps].sort(),
    )

    for (const action of catalogSettingsActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }
    assert.equal(catalogSettingsActions.length, 6)
    assert.deepEqual([...catalogSettingsAdminActions], [
        'setModelSettings',
        'clearModelSettings',
        'setModelVision',
        'setModelVoice',
    ])

    const entry = catalogEntry()
    const { request, calls } = await signedIn({
        [`GET ${baseSpace}/models`]: () => Response.json(spaceChoicesPayload()),
        [`PUT ${baseSpace}/model-favorites`]: () => new Response(null, { status: 204 }),
        [`GET ${baseConnection}/models`]: () => Response.json([entry]),
        [`PUT ${baseConnection}/model-settings`]: () => Response.json(entry),
        [`DELETE ${baseConnection}/model-settings?model=${encodeURIComponent(routedModel)}`]: () =>
            new Response(null, { status: 204 }),
        [`PUT ${baseConnection}/models/vision`]: () => Response.json(entry),
        [`PUT ${baseConnection}/models/voice`]: () => Response.json(entry),
    })

    const listed = await request('spaceModels', scope)
    assert.deepEqual(listed, spaceChoicesPayload())

    const favResult = await request('setModelFavorite', {
        ...scope,
        connectionId: ids.connection,
        model: ` ${routedModel} `,
        favorite: true,
    })
    assert.equal(favResult, undefined)

    const saved = await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        capabilities: { maxOutputSize: 8192 },
    })
    assert.deepEqual(saved, entry)

    const cleared = await request('clearModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
    })
    assert.equal(cleared, undefined)

    const vision = await request('setModelVision', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        readsImages: true,
    })
    assert.deepEqual(vision, entry)

    const voice = await request('setModelVoice', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        speechToText: false,
        textToSpeech: true,
        realtimeVoice: false,
    })
    assert.deepEqual(voice, entry)

    const hitRoutes = new Set(calls.map((call) => `${call.method} ${call.path}`))
    for (const op of opRoutes) {
        assert.equal(hitRoutes.has(op.route), true, `missing ${op.operationId} (${op.route})`)
    }

    // Verify required request keys match OpenAPI v1 schemas.
    const schemas = contract.components.schemas
    const favoriteCall = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/model-favorites'))
    assert.deepEqual(Object.keys(favoriteCall.body).sort(), [...schemas.SetModelFavoriteRequest.required].sort())

    const settingsCall = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/model-settings'))
    assert.deepEqual(Object.keys(settingsCall.body).sort(), [...schemas.SetModelSettingsRequest.required].sort())

    const visionCall = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/models/vision'))
    assert.deepEqual(Object.keys(visionCall.body).sort(), [...schemas.SetModelVisionRequest.required].sort())

    const voiceCall = calls.find((c) => c.method === 'PUT' && c.path.endsWith('/models/voice'))
    assert.deepEqual(Object.keys(voiceCall.body).sort(), [...schemas.SetModelVoiceRequest.required].sort())

    // Verify query encoding for routed model IDs with slashes, colons, @, and ? in ClearModelSettings.
    const clearCall = calls.find((c) => c.method === 'DELETE' && c.path.endsWith('/model-settings'))
    assert.equal(clearCall.search, `?model=${encodeURIComponent(routedModel)}`)
    assert.equal(clearCall.body, undefined)
})

test('setModelSettings preserves unedited operator capabilities, pricing, currency, and unknown future operator fields', async () => {
    const existing = {
        ...catalogEntry({
            capabilities: {
                contextSize: 128000,
                maxOutputSize: 4096, // provider default (NOT in operatorSet)
                toolCalling: true, // provider default (NOT in operatorSet)
                vision: true,
                visionSetByOperator: true,
                reasoning: true,
                reasoningEfforts: ['medium', 'high'],
                structuredOutput: true, // provider default (NOT in operatorSet)
                futureCapability: 'kept-cap',
                constructor: 'ignored',
            },
            price: {
                inputPerMillion: 2.5,
                outputPerMillion: 9, // provider default (NOT in operatorSet)
                cachedInputPerMillion: 0.75,
                currency: 'EUR',
                futurePrice: 1.25,
            },
            operatorSet: [
                'contextSize',
                'vision',
                'reasoningEfforts',
                'inputPerMillion',
                'cachedInputPerMillion',
                'futureCapability',
                'constructor',
                'toString',
                'futurePrice',
            ],
        }),
    }

    const { request, calls } = await signedIn({
        [`GET ${baseConnection}/models`]: () => Response.json([existing]),
        [`PUT ${baseConnection}/model-settings`]: ({ body }) => Response.json(catalogEntry({ model: body.model })),
    })

    // 1) Editing only one capability preserves all other operator capabilities, pricing, currency, and unknown fields,
    //    and NEVER promotes provider-only values (maxOutputSize, toolCalling, structuredOutput, outputPerMillion).
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        capabilities: { imageGeneration: true },
    })
    const firstPut = calls.at(-1).body
    assert.deepEqual(firstPut, {
        model: routedModel,
        capabilities: {
            futureCapability: 'kept-cap',
            contextSize: 128000,
            vision: true,
            reasoningEfforts: ['medium', 'high'],
            imageGeneration: true,
        },
        pricing: {
            futurePrice: 1.25,
            inputPerMillion: 2.5,
            cachedInputPerMillion: 0.75,
            currency: 'EUR',
        },
    })

    // 2) Editing only one price preserves all operator capabilities, other operator prices, and EUR currency.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        pricing: { outputPerMillion: '12.345678' },
    })
    const secondPut = calls.at(-1).body
    assert.deepEqual(secondPut, {
        model: routedModel,
        capabilities: {
            futureCapability: 'kept-cap',
            contextSize: 128000,
            vision: true,
            reasoningEfforts: ['medium', 'high'],
        },
        pricing: {
            futurePrice: 1.25,
            inputPerMillion: 2.5,
            outputPerMillion: 12.345678,
            cachedInputPerMillion: 0.75,
            currency: 'EUR',
        },
    })

    // 3) Clearing one capability field (vision: null) keeps contextSize and pricing intact.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        capabilities: { vision: null },
    })
    assert.deepEqual(calls.at(-1).body.capabilities, {
        futureCapability: 'kept-cap',
        contextSize: 128000,
        reasoningEfforts: ['medium', 'high'],
    })
    assert.deepEqual(calls.at(-1).body.pricing, {
        futurePrice: 1.25,
        inputPerMillion: 2.5,
        cachedInputPerMillion: 0.75,
        currency: 'EUR',
    })

    // 4) Passing capabilities: null clears all operator capabilities while preserving pricing.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        capabilities: null,
    })
    assert.equal(calls.at(-1).body.capabilities, null)
    assert.deepEqual(calls.at(-1).body.pricing, {
        futurePrice: 1.25,
        inputPerMillion: 2.5,
        cachedInputPerMillion: 0.75,
        currency: 'EUR',
    })

    // 5) Passing pricing: null clears all operator pricing while preserving capabilities.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        pricing: null,
    })
    assert.deepEqual(calls.at(-1).body.capabilities, {
        futureCapability: 'kept-cap',
        contextSize: 128000,
        vision: true,
        reasoningEfforts: ['medium', 'high'],
    })
    assert.equal(calls.at(-1).body.pricing, null)
})

test('setModelSettings handles reasoning=false clearing stored efforts, clearing last price, and adding a new model', async () => {
    const withReasoningAndPrice = catalogEntry({
        capabilities: { reasoning: true, reasoningEfforts: ['high'] },
        price: { inputPerMillion: 3, outputPerMillion: null, cachedInputPerMillion: null, currency: 'EUR' },
        operatorSet: ['reasoning', 'reasoningEfforts', 'inputPerMillion'],
    })

    const { request, calls } = await signedIn({
        [`GET ${baseConnection}/models`]: () => Response.json([withReasoningAndPrice]),
        [`PUT ${baseConnection}/model-settings`]: ({ body }) => Response.json(catalogEntry({ model: body.model })),
    })

    // Turning reasoning off clears unedited stored reasoningEfforts so the server accepts the write.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        capabilities: { reasoning: false },
    })
    assert.deepEqual(calls.at(-1).body.capabilities, { reasoning: false })

    // Clearing the last remaining price also clears dangling operator currency.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        pricing: { inputPerMillion: null },
    })
    assert.equal(calls.at(-1).body.pricing, null)

    // Adding a brand-new model not yet present in GET .../models works without `previous`.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: 'custom/local-model',
        capabilities: { contextSize: '32768', reasoning: true, reasoningEfforts: ['HIGH', 'high', 'low'] },
        pricing: { inputPerMillion: 0.000001, currency: 'eur' },
    })
    assert.deepEqual(calls.at(-1).body, {
        model: 'custom/local-model',
        capabilities: { contextSize: 32768, reasoning: true, reasoningEfforts: ['high', 'low'] },
        pricing: { inputPerMillion: 0.000001, currency: 'EUR' },
    })

    // Adding a bare new model with capabilities: null, pricing: null sends both as null.
    await request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: 'custom/bare-model',
        capabilities: null,
        pricing: null,
    })
    assert.deepEqual(calls.at(-1).body, {
        model: 'custom/bare-model',
        capabilities: null,
        pricing: null,
    })
})

test('setModelSettings detects stale conflicts on edited and coupled fields before writing', async () => {
    const previous = catalogEntry({
        capabilities: { contextSize: 64000, vision: false, reasoning: true, reasoningEfforts: ['low'] },
        price: { inputPerMillion: 5, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD' },
        operatorSet: ['contextSize', 'reasoning', 'reasoningEfforts', 'inputPerMillion'],
    })

    // 1) Another admin changed the same capability field -> stale, no PUT sent.
    {
        const held = catalogEntry({
            capabilities: { contextSize: 200000, vision: false, reasoning: true, reasoningEfforts: ['low'] },
            price: { inputPerMillion: 5, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD' },
            operatorSet: ['contextSize', 'reasoning', 'reasoningEfforts', 'inputPerMillion'],
        })
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([held]),
        })
        await assert.rejects(
            request('setModelSettings', {
                ...scope,
                connectionId: ids.connection,
                model: routedModel,
                capabilities: { contextSize: 128000 },
                previous,
            }),
            (error) => {
                assert.ok(error instanceof StaleModelCatalogSettings)
                assert.deepEqual(error.fields, ['contextSize'])
                assert.deepEqual(error.current, held)
                return true
            },
        )
        assert.deepEqual(
            calls.map((c) => `${c.method} ${c.path}`),
            [`GET ${baseConnection}/models`],
        )
    }

    // 2) Another admin changed currency USD -> EUR while caller only edited outputPerMillion -> stale ['currency'].
    {
        const held = catalogEntry({
            capabilities: { contextSize: 64000, vision: false, reasoning: true, reasoningEfforts: ['low'] },
            price: { inputPerMillion: 4.5, outputPerMillion: null, cachedInputPerMillion: null, currency: 'EUR' },
            operatorSet: ['contextSize', 'reasoning', 'reasoningEfforts', 'inputPerMillion'],
        })
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([held]),
        })
        await assert.rejects(
            request('setModelSettings', {
                ...scope,
                connectionId: ids.connection,
                model: routedModel,
                pricing: { outputPerMillion: 15 },
                previous,
            }),
            (error) => {
                assert.ok(error instanceof StaleModelCatalogSettings)
                assert.deepEqual(error.fields, ['currency'])
                return true
            },
        )
        assert.equal(calls.length, 1)
    }

    // 3) Another admin changed reasoning true -> false while caller edited reasoningEfforts -> stale ['reasoning', 'reasoningEfforts'].
    {
        const held = catalogEntry({
            capabilities: { contextSize: 64000, vision: false, reasoning: false, reasoningEfforts: [] },
            price: { inputPerMillion: 5, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD' },
            operatorSet: ['contextSize', 'reasoning', 'inputPerMillion'],
        })
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([held]),
        })
        await assert.rejects(
            request('setModelSettings', {
                ...scope,
                connectionId: ids.connection,
                model: routedModel,
                capabilities: { reasoningEfforts: ['medium', 'high'] },
                previous,
            }),
            (error) => {
                assert.ok(error instanceof StaleModelCatalogSettings)
                assert.deepEqual(error.fields, ['reasoning', 'reasoningEfforts'])
                return true
            },
        )
        assert.equal(calls.length, 1)
    }

    // 4) Another admin edited an UNRELATED field (vision) while caller edited outputPerMillion -> succeeds and preserves vision!
    {
        const held = catalogEntry({
            capabilities: { contextSize: 64000, vision: true, reasoning: true, reasoningEfforts: ['low'] },
            price: { inputPerMillion: 5, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD' },
            operatorSet: ['contextSize', 'vision', 'reasoning', 'reasoningEfforts', 'inputPerMillion'],
        })
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([held]),
            [`PUT ${baseConnection}/model-settings`]: () => Response.json(held),
        })
        await request('setModelSettings', {
            ...scope,
            connectionId: ids.connection,
            model: routedModel,
            pricing: { outputPerMillion: 15 },
            previous,
        })
        assert.equal(calls.length, 2)
        assert.equal(calls[1].body.capabilities.vision, true)
        assert.equal(calls[1].body.pricing.outputPerMillion, 15)
        assert.equal(calls[1].body.pricing.inputPerMillion, 5)
    }

    // 5) Previous snapshot provided for a model no longer in catalog -> 404 before PUT.
    {
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([]),
        })
        await assert.rejects(
            request('setModelSettings', {
                ...scope,
                connectionId: ids.connection,
                model: routedModel,
                capabilities: { vision: true },
                previous,
            }),
            (error) => error instanceof ApiError && error.status === 404,
        )
        assert.equal(calls.length, 1)
    }
})

test('setModelVoice preserves unedited voice flags on partial edits and guards stale snapshots', async () => {
    const held = catalogEntry({
        capabilities: {
            speechToText: true,
            textToSpeech: true,
            realtimeVoice: false,
            voiceSetByOperator: true,
        },
    })

    // 1) Partial voice edit reads catalog and preserves unedited speechToText and textToSpeech.
    {
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([held]),
            [`PUT ${baseConnection}/models/voice`]: () => Response.json(held),
        })
        await request('setModelVoice', {
            ...scope,
            connectionId: ids.connection,
            model: routedModel,
            realtimeVoice: true,
        })
        assert.equal(calls.length, 2)
        assert.equal(calls[0].method, 'GET')
        assert.deepEqual(calls[1].body, {
            model: routedModel,
            speechToText: true,
            textToSpeech: true,
            realtimeVoice: true,
        })
    }

    // 2) Full voice edit with no previous sends one single PUT (no extra GET).
    {
        const { request, calls } = await signedIn({
            [`PUT ${baseConnection}/models/voice`]: () => Response.json(held),
        })
        await request('setModelVoice', {
            ...scope,
            connectionId: ids.connection,
            model: routedModel,
            speechToText: false,
            textToSpeech: false,
            realtimeVoice: false,
        })
        assert.equal(calls.length, 1)
        assert.deepEqual(calls[0].body, {
            model: routedModel,
            speechToText: false,
            textToSpeech: false,
            realtimeVoice: false,
        })
    }

    // 3) Stale voice edit against previous refuses before PUT.
    {
        const previous = catalogEntry({
            capabilities: { speechToText: false, textToSpeech: true, realtimeVoice: false },
        })
        const { request, calls } = await signedIn({
            [`GET ${baseConnection}/models`]: () => Response.json([held]),
        })
        await assert.rejects(
            request('setModelVoice', {
                ...scope,
                connectionId: ids.connection,
                model: routedModel,
                speechToText: false,
                previous,
            }),
            (error) => {
                assert.ok(error instanceof StaleModelCatalogSettings)
                assert.deepEqual(error.fields, ['speechToText'])
                return true
            },
        )
        assert.equal(calls.length, 1)
    }
})

test('setModelVision sends single PUT by default and checks staleness when previous is supplied', async () => {
    const held = catalogEntry({
        capabilities: { vision: true, visionSetByOperator: true },
    })
    const { request, calls } = await signedIn({
        [`PUT ${baseConnection}/models/vision`]: () => Response.json(held),
        [`GET ${baseConnection}/models`]: () => Response.json([held]),
    })

    // Without previous: one single PUT.
    await request('setModelVision', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        readsImages: true,
    })
    assert.equal(calls.length, 1)
    assert.deepEqual(calls[0].body, { model: routedModel, readsImages: true })

    // With stale previous (saw vision: false, wants to clear -> server has vision: true): rejects before PUT.
    const previous = catalogEntry({
        capabilities: { vision: false, visionSetByOperator: false },
    })
    await assert.rejects(
        request('setModelVision', {
            ...scope,
            connectionId: ids.connection,
            model: routedModel,
            readsImages: false,
            previous,
        }),
        (error) => error instanceof StaleModelCatalogSettings && error.fields[0] === 'vision',
    )
    assert.equal(calls.length, 2) // only the GET was added, no PUT
})

test('all six actions guard against stale spaces and never switch the active workspace back', async () => {
    const { request, calls } = await signedIn({
        [`GET ${baseSpace}/models`]: () => Response.json(spaceChoicesPayload()),
    })
    // Bind active space to ids.space.
    await request('spaceModels', scope)
    assert.equal(calls.length, 1)

    const staleCalls = [
        ['spaceModels', otherScope],
        ['setModelFavorite', { ...otherScope, connectionId: ids.connection, model: 'm', favorite: true }],
        ['setModelSettings', { ...otherScope, connectionId: ids.connection, model: 'm', capabilities: { vision: true } }],
        ['clearModelSettings', { ...otherScope, connectionId: ids.connection, model: 'm' }],
        ['setModelVision', { ...otherScope, connectionId: ids.connection, model: 'm', readsImages: true }],
        ['setModelVoice', { ...otherScope, connectionId: ids.connection, model: 'm', textToSpeech: true }],
    ]
    for (const [action, args] of staleCalls) {
        await assert.rejects(request(action, args), /another space/, action)
    }
    // Zero network requests went out for any stale-space action, and active space is still ids.space.
    assert.equal(calls.length, 1)
    await request('spaceModels', scope)
    assert.equal(calls.length, 2)
})

test('mid-flight session reset aborts before follow-up PUT and surfaces session-changed error', async () => {
    let releaseGet
    const getPending = new Promise((resolve) => {
        releaseGet = resolve
    })
    let putSent = false
    const { request } = await signedIn({
        [`GET ${baseConnection}/models`]: async () => {
            await getPending
            return Response.json([catalogEntry()])
        },
        [`PUT ${baseConnection}/model-settings`]: () => {
            putSent = true
            return Response.json(catalogEntry())
        },
    })

    const inflight = request('setModelSettings', {
        ...scope,
        connectionId: ids.connection,
        model: routedModel,
        capabilities: { vision: true },
    })
    await Promise.resolve()
    await request('logout')
    releaseGet()

    await assert.rejects(inflight, /session changed/i)
    assert.equal(putSent, false)
})

test('no automatic retries on 400, 401, 403, 404, 429, 500, 503, redirect, or network failure', async () => {
    const cases = [
        {
            name: '400 specific provider message',
            response: () => problem(400, 'This provider reports its own capabilities.'),
            action: 'setModelVision',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o', readsImages: true },
            check: (e) => e instanceof ApiError && e.status === 400 && e.message === 'This provider reports its own capabilities.',
        },
        {
            name: '401 unauthorized',
            response: () => problem(401, 'Sign in again.'),
            action: 'spaceModels',
            args: scope,
            check: (e) => e instanceof ApiError && e.status === 401,
        },
        {
            name: '403 generic admin refusal mapped clearly',
            response: () => new Response('', { status: 403 }),
            action: 'clearModelSettings',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o' },
            check: (e) => e instanceof ApiError && e.status === 403 && /owners and admins/.test(e.message),
        },
        {
            name: '403 generic member refusal on spaceModels',
            response: () => new Response('', { status: 403 }),
            action: 'spaceModels',
            args: scope,
            check: (e) => e instanceof ApiError && e.status === 403 && /cannot view models/.test(e.message),
        },
        {
            name: '404 generic refusal on favorite',
            response: () => new Response('', { status: 404 }),
            action: 'setModelFavorite',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o', favorite: false },
            check: (e) => e instanceof ApiError && e.status === 404 && /model connection or space/.test(e.message),
        },
        {
            name: '429 rate limit',
            response: () => problem(429, 'Too many requests.'),
            action: 'setModelFavorite',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o', favorite: true },
            check: (e) => e instanceof ApiError && e.status === 429,
        },
        {
            name: '500 server error',
            response: () => problem(500, 'Server failure.'),
            action: 'setModelVoice',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o', speechToText: true, textToSpeech: false, realtimeVoice: false },
            check: (e) => e instanceof ApiError && e.status === 500,
        },
        {
            name: '503 unavailable',
            response: () => problem(503, 'Unavailable.'),
            action: 'clearModelSettings',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o' },
            check: (e) => e instanceof ApiError && e.status === 503,
        },
        {
            name: '302 redirect refused',
            response: () => new Response(null, { status: 302, headers: { location: 'https://evil.example/' } }),
            action: 'spaceModels',
            args: scope,
            check: (e) => e instanceof ApiError && e.status === 0 && /redirected/.test(e.message),
        },
        {
            name: 'network TypeError',
            response: () => {
                throw new TypeError('network down')
            },
            action: 'setModelFavorite',
            args: { ...scope, connectionId: ids.connection, model: 'gpt-4o', favorite: true },
            check: (e) => e instanceof Error && /Couldn’t connect/.test(e.message),
        },
    ]

    for (const item of cases) {
        let attempts = 0
        const routes = {
            [`GET ${baseSpace}/models`]: () => {
                attempts += 1
                return item.response()
            },
            [`PUT ${baseSpace}/model-favorites`]: () => {
                attempts += 1
                return item.response()
            },
            [`DELETE ${baseConnection}/model-settings`]: () => {
                attempts += 1
                return item.response()
            },
            [`PUT ${baseConnection}/models/vision`]: () => {
                attempts += 1
                return item.response()
            },
            [`PUT ${baseConnection}/models/voice`]: () => {
                attempts += 1
                return item.response()
            },
        }
        const { request } = await signedIn(routes)
        await assert.rejects(request(item.action, item.args), item.check, item.name)
        assert.equal(attempts, 1, `${item.name} must not retry`)
    }
})

test('client-side validation rejects invalid inputs before reaching the network', async () => {
    const { request, calls } = await signedIn({
        [`GET ${baseConnection}/models`]: () => Response.json([catalogEntry({ capabilities: { reasoning: false, reasoningEfforts: [] }, operatorSet: [] })]),
    })

    const badBeforeNetwork = [
        ['setModelFavorite', { ...scope, connectionId: 'not-a-uuid', model: 'm', favorite: true }],
        ['setModelFavorite', { ...scope, connectionId: '00000000-0000-0000-0000-000000000000', model: 'm', favorite: true }],
        ['setModelFavorite', { ...scope, connection: ids.connection, connectionId: ids.otherConnection, model: 'm', favorite: true }],
        ['setModelFavorite', { ...scope, connectionId: ids.connection, model: '   ', favorite: true }],
        ['setModelFavorite', { ...scope, connectionId: ids.connection, model: 'a'.repeat(201), favorite: true }],
        ['setModelFavorite', { ...scope, connectionId: ids.connection, model: 'bad\nmodel', favorite: true }],
        ['setModelFavorite', { ...scope, connectionId: ids.connection, model: 'm', favorite: 'yes' }],
        ['clearModelSettings', { ...scope, connectionId: ids.connection, model: '' }],
        ['setModelVision', { ...scope, connectionId: ids.connection, model: 'm', readsImages: 'true' }],
        ['setModelVoice', { ...scope, connectionId: ids.connection, model: 'm' }],
        ['setModelVoice', { ...scope, connectionId: ids.connection, model: 'm', speechToText: 1 }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm' }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', contextSize: 1000 }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: {} }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: { typo: true } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: { contextSize: 0 } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: { contextSize: 1.5 } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: { maxOutputSize: 2147483648 } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: { reasoningEfforts: ['turbo'] } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', pricing: {} }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', pricing: { inputPerMillion: -1 } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', pricing: { inputPerMillion: 0.0000001 } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', pricing: { inputPerMillion: '1.1234567' } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', pricing: { currency: 'US' } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', pricing: { currency: '12$' } }],
        ['setModelSettings', { ...scope, connectionId: ids.connection, model: 'm', capabilities: { vision: true }, previous: catalogEntry({ model: 'other' }) }],
    ]

    for (const [action, args] of badBeforeNetwork) {
        await assert.rejects(
            request(action, args),
            (error) => error instanceof CatalogSettingsProblem,
            `${action} ${JSON.stringify(args)}`,
        )
    }
    assert.equal(calls.length, 0)

    // Reasoning efforts on a non-reasoning model fails after GET without sending PUT.
    await assert.rejects(
        request('setModelSettings', {
            ...scope,
            connectionId: ids.connection,
            model: routedModel,
            capabilities: { reasoningEfforts: ['high'] },
        }),
        (error) => error instanceof CatalogSettingsProblem && /thinks before answering/.test(error.message),
    )
    assert.equal(calls.length, 1)
    assert.equal(calls[0].method, 'GET')
})

test('response projection strips extra fields, reads numeric strings per OpenAPI v1, and rejects secret-like fields', () => {
    const projected = readModelCatalogEntry({
        ...catalogEntry({
            capabilities: { contextSize: '262144', maxOutputSize: '32768' },
            price: { inputPerMillion: '0.000001', outputPerMillion: '15.50', cachedInputPerMillion: null, currency: 'USD' },
        }),
        extraUnexpectedField: 'dropped',
    })
    assert.equal(projected.capabilities.contextSize, 262144)
    assert.equal(projected.capabilities.maxOutputSize, 32768)
    assert.equal(projected.price.inputPerMillion, 0.000001)
    assert.equal(projected.price.outputPerMillion, 15.5)
    assert.equal('extraUnexpectedField' in projected, false)

    assert.throws(
        () => readModelCatalogEntry({ ...catalogEntry(), apiKey: 'leaked' }),
        CatalogSettingsProblem,
    )
    assert.throws(
        () =>
            readSpaceModelChoices({
                ...spaceChoicesPayload(),
                models: [{ ...spaceChoicesPayload().models[0], bearerToken: 'leaked' }],
            }),
        CatalogSettingsProblem,
    )
})

test('handler rejects unknown actions directly without hitting http', async () => {
    let called = false
    const fakeHttp = {
        spaceId: ids.space,
        async request() {
            called = true
            return { status: 200, value: {} }
        },
    }
    await assert.rejects(handleCatalogSettings(fakeHttp, 'unknownCatalogAction', {}), /no HTTP mapping/)
    assert.equal(called, false)
})
