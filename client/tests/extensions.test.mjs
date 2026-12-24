import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import {
    connectExtensionBodyOf,
    decodeExtensionFileBytes,
    encodeUtf8,
    extensionFileMaxBytes,
    ExtensionProblem,
    extensionSecretMaxLength,
    readExtensionPreview,
    readExtensionSummary,
    validateExtensionText,
} from '../src/extensions.ts'
import { extensionActions, extensionWrites } from '../src/extensionHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    extension: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    tool: '33333333-3333-4333-8333-333333333333',
}

const extensionsBase = `/api/spaces/${ids.space}/extensions`
const scope = { account: 'owner@example.com', space: ids.space }
const otherScope = { account: 'owner@example.com', space: ids.otherSpace }
const secretSettingValue = `ext_secret_${crypto.randomUUID().replaceAll('-', '')}`
const secretHeaderValue = `Bearer hdr_${crypto.randomUUID().replaceAll('-', '')}`

function samplePackageObject(overrides = {}) {
    return {
        version: 2,
        id: 'sample.helpdesk',
        name: 'Sample helpdesk',
        description: 'A sample desk, its look, and a rule for it.',
        settings: [
            {
                key: 'region',
                label: 'Region',
                type: 'choice',
                choices: ['eu', 'us'],
                default: 'eu',
            },
            {
                key: 'token',
                label: 'API key',
                type: 'secret',
                help: 'Under Account, then API.',
            },
        ],
        contents: [
            {
                kind: 'mcp_connection',
                name: 'Helpdesk',
                url: 'https://{region}.tools.example.test/mcp',
                auth: 'header',
                headerName: 'Authorization',
                headerTemplate: 'Bearer {token}',
                suggestedTools: [{ name: 'lookup', why: 'Finds a ticket.' }],
            },
            {
                kind: 'rule',
                name: 'Ask before closing a ticket',
                checkpoint: 'before_tool',
                effect: 'ask',
                conditions: [{ kind: 'tool_is', tools: ['close'] }],
            },
        ],
        ...overrides,
    }
}

function wireParts(overrides = {}) {
    return {
        settings: [
            {
                key: 'region',
                label: 'Region',
                type: 'choice',
                help: '',
                choices: ['eu', 'us'],
                default: 'eu',
                extraSettingField: 'ignored',
            },
            {
                key: 'token',
                label: 'API key',
                type: 'secret',
                help: 'Under Account, then API.',
                choices: [],
                default: null,
            },
        ],
        themes: [
            {
                id: 'sample-dusk',
                name: 'Sample dusk',
                intent: 'Calm contrast.',
                extraThemeField: 'ignored',
            },
        ],
        rules: [
            {
                name: 'Ask before closing a ticket',
                enabled: true,
                checkpoint: 'before_tool',
                effect: 'ask',
                conditions: [
                    {
                        kind: 'tool_is',
                        tools: ['close'],
                        toolKinds: null,
                        argument: null,
                        entries: null,
                        pattern: null,
                        builtin: null,
                        from: null,
                        to: null,
                        weekdays: null,
                        timeZone: null,
                        counter: null,
                        limit: null,
                        statement: null,
                        minConfidence: null,
                    },
                ],
                position: null,
                locked: false,
            },
        ],
        skills: [{ name: 'close-a-ticket', description: 'Close a ticket with a summary.', extraSkillField: 'ignored' }],
        extraPartsField: 'ignored',
        ...overrides,
    }
}

const projectedParts = {
    settings: [
        {
            key: 'region',
            label: 'Region',
            type: 'choice',
            help: '',
            choices: ['eu', 'us'],
            default: 'eu',
        },
        {
            key: 'token',
            label: 'API key',
            type: 'secret',
            help: 'Under Account, then API.',
            choices: [],
            default: null,
        },
    ],
    themes: [{ id: 'sample-dusk', name: 'Sample dusk', intent: 'Calm contrast.' }],
    rules: [
        {
            name: 'Ask before closing a ticket',
            enabled: true,
            checkpoint: 'before_tool',
            effect: 'ask',
            conditions: [{ kind: 'tool_is', tools: ['close'] }],
            locked: false,
        },
    ],
    skills: [{ name: 'close-a-ticket', description: 'Close a ticket with a summary.' }],
}

function wirePreview(overrides = {}) {
    return {
        packageId: 'sample.helpdesk',
        name: 'Sample helpdesk',
        description: 'A sample desk, its look, and a rule for it.',
        alreadyInstalled: false,
        connection: {
            name: 'Helpdesk',
            url: 'https://eu.tools.example.test/mcp',
            host: 'eu.tools.example.test',
            auth: 'header',
            headerName: 'Authorization',
            isLocal: false,
            available: true,
            dependsOnSettings: false,
            asksForHeader: false,
            suggestedTools: [{ name: 'lookup', why: 'Finds a ticket.', extraToolField: 'ignored' }],
            extraConnField: 'ignored',
        },
        parts: wireParts(),
        extraPreviewField: 'ignored',
        ...overrides,
    }
}

function wireSummary(overrides = {}) {
    return {
        id: ids.extension,
        packageId: 'sample.helpdesk',
        name: 'Sample helpdesk',
        description: 'A sample desk, its look, and a rule for it.',
        installedAt: '2026-12-20T01:00:00Z',
        filledSettings: {},
        connection: {
            name: 'Helpdesk',
            url: 'https://eu.tools.example.test/mcp',
            host: 'eu.tools.example.test',
            auth: 'header',
            headerName: 'Authorization',
            isLocal: false,
            available: true,
            dependsOnSettings: false,
            asksForHeader: false,
            connectionId: null,
            status: null,
            problem: null,
            tools: [{ name: 'lookup', why: 'Finds a ticket.', toolId: null, extra: 'ignored' }],
            extraConnField: 'ignored',
        },
        parts: wireParts(),
        extraSummaryField: 'ignored',
        ...overrides,
    }
}

function wireConnectedSummary(overrides = {}) {
    return wireSummary({
        filledSettings: { region: 'us' },
        connection: {
            name: 'Helpdesk',
            url: 'https://us.tools.example.test/mcp',
            host: 'us.tools.example.test',
            auth: 'header',
            headerName: 'Authorization',
            isLocal: false,
            available: true,
            dependsOnSettings: false,
            asksForHeader: false,
            connectionId: ids.connection,
            status: 'ready',
            problem: null,
            tools: [{ name: 'lookup', why: 'Finds a ticket.', toolId: ids.tool }],
        },
        ...overrides,
    })
}

function problem(status, title, extras = {}) {
    return Response.json(
        { status, title, ...extras },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

async function signedIn(routes, { role = 'admin', mode = 'browser', store, files, timeoutMs } = {}) {
    const calls = []
    const request = createApiTransport({
        mode,
        store: store ?? (mode === 'device' ? memoryStore() : undefined),
        files,
        timeoutMs,
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const parsed = new URL(url)
            const path = parsed.pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role },
                    ],
                })
            }
            if (path === '/api/native/session') {
                return Response.json({
                    accessToken: 'native-access',
                    refreshToken: 'native-refresh',
                    expiresIn: 600,
                })
            }
            if (path === '/api/sign-out') return new Response(null, { status: 204 })
            const route = `${init.method} ${path}`
            calls.push({
                route,
                body: init.body === undefined ? undefined : JSON.parse(init.body),
                headers: init.headers,
            })
            if (typeof routes === 'function') return routes(route, init, parsed)
            if (!routes[route]) throw new Error(`unexpected ${route}`)
            return routes[route](init)
        },
    })
    await request('login', {
        address: 'https://example.com',
        email: 'owner@example.com',
        password: 'secret-password',
    })
    return { request, calls }
}

test('the five registered extension actions match OpenAPI v1 and Python routes', async () => {
    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const pyRoutes = readFileSync(new URL('../../backend/drover/extensions/routes.py', import.meta.url), 'utf8')
    const pyPackage = readFileSync(new URL('../../backend/drover/extensions/package.py', import.meta.url), 'utf8')

    const contractRoutes = [
        '/api/spaces/{spaceId}/extensions',
        '/api/spaces/{spaceId}/extensions/preview',
        '/api/spaces/{spaceId}/extensions/{extensionId}/connection',
        '/api/spaces/{spaceId}/extensions/{extensionId}',
    ].flatMap((path) =>
        Object.entries(contract.paths[path]).map(([method, op]) => ({
            route: `${method.toUpperCase()} ${path
                .replace('{spaceId}', ids.space)
                .replace('{extensionId}', ids.extension)}`,
            operationId: op.operationId,
        })),
    )

    assert.deepEqual(
        contractRoutes.map((entry) => entry.operationId).sort(),
        ['ConnectExtension', 'ImportExtension', 'ListExtensions', 'PreviewExtension', 'RemoveExtension'],
    )

    // Verify actual Python route decorators, status codes, secret repr suppression, and bounds.
    assert.match(pyRoutes, /prefix="\/api\/spaces\/\{space_id:uuid\}"/)
    assert.match(pyRoutes, /@router\.get\("\/extensions"\)/)
    assert.match(pyRoutes, /@router\.post\("\/extensions\/preview"\)/)
    assert.match(pyRoutes, /@router\.post\("\/extensions", status_code=201\)/)
    assert.match(pyRoutes, /@router\.post\("\/extensions\/\{extension_id:uuid\}\/connection"\)/)
    assert.match(pyRoutes, /@router\.delete\("\/extensions\/\{extension_id:uuid\}", status_code=204\)/)
    assert.match(pyPackage, /acceptLocalAddress: bool = False/)
    assert.match(pyPackage, /headerValue: str \| None = Field\(None, repr=False\)/)
    assert.match(pyPackage, /settings: dict\[str, str\] \| None = Field\(None, repr=False\)/)
    assert.match(pyPackage, /256 \* 1024/)
    assert.match(pyPackage, /4096 if self\.type == "secret" else 200/)

    assert.deepEqual(
        [...extensionActions],
        ['extensions', 'previewExtension', 'importExtension', 'connectExtension', 'removeExtension'],
    )
    assert.deepEqual(
        [...extensionWrites],
        ['previewExtension', 'importExtension', 'connectExtension', 'removeExtension'],
    )
    for (const action of extensionActions) {
        assert.ok(implementedActions.includes(action), action)
    }

    const rawPackage = JSON.stringify(samplePackageObject(), null, 2)
    const { request, calls } = await signedIn({
        [`GET ${extensionsBase}`]: () => Response.json([wireSummary()]),
        [`POST ${extensionsBase}/preview`]: () => Response.json(wirePreview()),
        [`POST ${extensionsBase}`]: () =>
            Response.json(wireSummary(), {
                status: 201,
                headers: { location: `${extensionsBase}/${ids.extension}` },
            }),
        [`POST ${extensionsBase}/${ids.extension}/connection`]: () => Response.json(wireConnectedSummary()),
        [`DELETE ${extensionsBase}/${ids.extension}`]: () => new Response(null, { status: 204 }),
    })

    const listed = await request('extensions', scope)
    assert.deepEqual(listed, [
        {
            id: ids.extension,
            packageId: 'sample.helpdesk',
            name: 'Sample helpdesk',
            description: 'A sample desk, its look, and a rule for it.',
            installedAt: '2026-12-20T01:00:00Z',
            filledSettings: {},
            connection: {
                name: 'Helpdesk',
                url: 'https://eu.tools.example.test/mcp',
                host: 'eu.tools.example.test',
                auth: 'header',
                headerName: 'Authorization',
                isLocal: false,
                available: true,
                dependsOnSettings: false,
                asksForHeader: false,
                connectionId: null,
                status: null,
                problem: null,
                tools: [{ name: 'lookup', why: 'Finds a ticket.', toolId: null }],
            },
            parts: projectedParts,
        },
    ])

    const preview = await request('previewExtension', { ...scope, package: rawPackage })
    assert.equal(typeof preview.reviewId, 'string')
    assert.deepEqual(preview, {
        reviewId: preview.reviewId,
        packageId: 'sample.helpdesk',
        name: 'Sample helpdesk',
        description: 'A sample desk, its look, and a rule for it.',
        alreadyInstalled: false,
        canImport: true,
        connection: {
            name: 'Helpdesk',
            url: 'https://eu.tools.example.test/mcp',
            host: 'eu.tools.example.test',
            auth: 'header',
            headerName: 'Authorization',
            isLocal: false,
            available: true,
            dependsOnSettings: false,
            asksForHeader: false,
            suggestedTools: [{ name: 'lookup', why: 'Finds a ticket.' }],
        },
        parts: projectedParts,
    })

    const imported = await request('importExtension', {
        ...scope,
        reviewId: preview.reviewId,
        confirmed: true,
        package: rawPackage,
    })
    assert.equal(imported.id, ids.extension)
    assert.equal(imported.connection.connectionId, null)

    const connected = await request('connectExtension', {
        ...scope,
        extension: ids.extension,
        settings: { region: 'us', token: secretSettingValue },
    })
    assert.equal(connected.connection.connectionId, ids.connection)
    assert.equal(connected.connection.status, 'ready')
    assert.deepEqual(connected.filledSettings, { region: 'us' })
    assert.equal(connected.connection.tools[0].toolId, ids.tool)
    assert.equal(JSON.stringify(connected).includes(secretSettingValue), false)

    const removed = await request('removeExtension', { ...scope, extensionId: ids.extension })
    assert.equal(removed, undefined)

    assert.deepEqual(
        calls.map((entry) => entry.route).sort(),
        contractRoutes.map((entry) => entry.route).sort(),
    )
    assert.deepEqual(calls[1].body, { package: rawPackage })
    assert.deepEqual(calls[2].body, { package: rawPackage })
    assert.deepEqual(calls[3].body, {
        acceptLocalAddress: false,
        settings: { region: 'us', token: secretSettingValue },
    })
})

test('importExtension requires explicit review of exact input, is single-use, and blocks alreadyInstalled', async () => {
    const rawPackage = JSON.stringify(samplePackageObject(), null, 2)
    let previewCalls = 0
    let importCalls = 0
    const { request, calls } = await signedIn({
        [`POST ${extensionsBase}/preview`]: () => {
            previewCalls += 1
            return Response.json(wirePreview({ alreadyInstalled: previewCalls === 3 }))
        },
        [`POST ${extensionsBase}`]: () => {
            importCalls += 1
            return Response.json(wireSummary(), { status: 201 })
        },
        [`DELETE ${extensionsBase}/${ids.extension}`]: () => new Response(null, { status: 204 }),
    })

    // Cannot import without preview or confirmation.
    await assert.rejects(
        request('importExtension', { ...scope, package: rawPackage }),
        /Review and confirm/,
    )
    await assert.rejects(
        request('importExtension', { ...scope, confirmed: true, package: rawPackage }),
        /Preview the extension file/,
    )
    await assert.rejects(
        request('importExtension', { ...scope, confirmed: true, reviewId: 'extension-import-999' }),
        /Preview the extension file again/,
    )
    await assert.rejects(
        request('importExtension', { ...scope, confirmed: true, reviewId: 'x', url: 'https://evil.test/ext.json' }),
        /not a web address/,
    )
    await assert.rejects(
        request('importExtension', { ...scope, confirmed: true, reviewId: 'x', source: 'file' }),
        /Preview the extension file/,
    )
    assert.equal(calls.length, 0)

    const firstPreview = await request('previewExtension', { ...scope, package: rawPackage })
    assert.equal(previewCalls, 1)

    // Any modification (even trailing whitespace) after preview is refused before the network.
    await assert.rejects(
        request('importExtension', {
            ...scope,
            reviewId: firstPreview.reviewId,
            confirmed: true,
            package: `${rawPackage} `,
        }),
        /extension file changed/,
    )
    await assert.rejects(
        request('importExtension', {
            ...scope,
            reviewId: firstPreview.reviewId,
            confirmed: false,
            package: rawPackage,
        }),
        /Review and confirm/,
    )
    assert.equal(importCalls, 0)

    // Exact match succeeds once, then the reviewId is consumed and cannot be replayed.
    await request('importExtension', {
        ...scope,
        reviewId: firstPreview.reviewId,
        confirmed: true,
        package: rawPackage,
    })
    assert.equal(importCalls, 1)
    await assert.rejects(
        request('importExtension', {
            ...scope,
            reviewId: firstPreview.reviewId,
            confirmed: true,
            package: rawPackage,
        }),
        /Preview the extension file again/,
    )
    assert.equal(importCalls, 1)

    // Removing an extension clears any staged review.
    const secondPreview = await request('previewExtension', { ...scope, package: rawPackage })
    await request('removeExtension', { ...scope, extension: ids.extension })
    await assert.rejects(
        request('importExtension', { ...scope, reviewId: secondPreview.reviewId, confirmed: true }),
        /Preview the extension file again/,
    )
    assert.equal(importCalls, 1)

    // Previewing an already-installed extension returns canImport: false and refuses import.
    const installedPreview = await request('previewExtension', { ...scope, package: rawPackage })
    assert.equal(installedPreview.alreadyInstalled, true)
    assert.equal(installedPreview.canImport, false)
    await assert.rejects(
        request('importExtension', { ...scope, reviewId: installedPreview.reviewId, confirmed: true }),
        /already installed/,
    )
    assert.equal(importCalls, 1)
})

test('failed preview clears earlier staged review and file picker enforces bounds and cleanup', async () => {
    const rawPackage = JSON.stringify(samplePackageObject())
    let released = 0
    let pickBehavior = 'valid'
    const picks = []

    const { request, calls } = await signedIn(
        {
            [`POST ${extensionsBase}/preview`]: () => {
                if (pickBehavior === 'server-fail') {
                    return problem(400, 'The extension file is invalid or uses an unsupported feature.')
                }
                return Response.json(wirePreview())
            },
            [`POST ${extensionsBase}`]: () => Response.json(wireSummary(), { status: 201 }),
        },
        {
            files: {
                pick: async (req) => {
                    picks.push(req)
                    if (pickBehavior === 'cancel') return null
                    if (pickBehavior === 'oversize-stream') {
                        const big = new Uint8Array(extensionFileMaxBytes + 1).fill(0x20)
                        const handle = bytesHandle({
                            localId: 'big',
                            name: 'huge.ext.json',
                            bytes: big,
                            contentType: 'application/json',
                        })
                        handle.size = 0
                        const orig = handle.release
                        handle.release = () => {
                            released += 1
                            return orig()
                        }
                        return handle
                    }
                    if (pickBehavior === 'bad-utf8') {
                        const handle = bytesHandle({
                            localId: 'bad',
                            name: 'bad.ext.json',
                            bytes: new Uint8Array([0xff, 0xfe]),
                            contentType: 'application/json',
                        })
                        const orig = handle.release
                        handle.release = () => {
                            released += 1
                            return orig()
                        }
                        return handle
                    }
                    const handle = bytesHandle({
                        localId: 'picked-ext',
                        name: '../../evil\x00/helpdesk.ext.json',
                        bytes: encodeUtf8(rawPackage),
                        contentType: 'application/json',
                    })
                    const orig = handle.release
                    handle.release = () => {
                        released += 1
                        return orig()
                    }
                    return handle
                },
            },
        },
    )

    // Cancel returns null with zero network calls.
    pickBehavior = 'cancel'
    assert.equal(await request('previewExtension', { ...scope, source: 'file', ticket: 7 }), null)
    assert.equal(picks[0].ticket, 7)
    assert.equal(calls.length, 0)

    // Oversize stream and invalid UTF-8 fail locally and always release the handle.
    pickBehavior = 'oversize-stream'
    await assert.rejects(request('previewExtension', { ...scope, source: 'file' }), /256 KB/)
    assert.equal(released, 1)
    assert.equal(calls.length, 0)

    pickBehavior = 'bad-utf8'
    await assert.rejects(request('previewExtension', { ...scope, source: 'file' }), /UTF-8/)
    assert.equal(released, 2)
    assert.equal(calls.length, 0)

    // Valid picked file sanitizes filename, releases handle, and stages exact bytes for import.
    pickBehavior = 'valid'
    const preview = await request('previewExtension', { ...scope, source: 'file' })
    assert.equal(preview.fileName, 'helpdesk.ext.json')
    assert.equal(released, 3)

    // A subsequent server failure on preview clears the earlier staged review.
    pickBehavior = 'server-fail'
    await assert.rejects(
        request('previewExtension', { ...scope, package: rawPackage }),
        (error) => error instanceof ApiError && error.status === 400,
    )
    await assert.rejects(
        request('importExtension', { ...scope, reviewId: preview.reviewId, confirmed: true }),
        /Preview the extension file again/,
    )

    // Providing both text and file source fails closed.
    await assert.rejects(
        request('previewExtension', { ...scope, source: 'file', package: rawPackage }),
        /not both/,
    )
    // Providing a remote URL fails closed.
    await assert.rejects(
        request('previewExtension', { ...scope, url: 'https://example.test/ext.json' }),
        /not a web address/,
    )
})

test('untrusted extension input stays inert and rejects malformed, oversized, or secret-leaking payloads', async () => {
    // Untrusted HTML/script/template text stays inert plain data.
    const xssText = '<script>alert("xss")</script> {token}'
    const inertPackage = JSON.stringify(
        samplePackageObject({
            name: xssText,
            description: xssText,
        }),
    )
    assert.equal(validateExtensionText(inertPackage), inertPackage)
    const inertPreview = readExtensionPreview(
        wirePreview({
            name: xssText,
            description: xssText,
            connection: {
                ...wirePreview().connection,
                url: 'https://{region}.tools.example.test/mcp',
                host: '{region}.tools.example.test',
                dependsOnSettings: true,
            },
        }),
        'rev-1',
    )
    assert.equal(inertPreview.name, xssText)
    assert.equal(inertPreview.description, xssText)
    assert.equal(inertPreview.connection.url, 'https://{region}.tools.example.test/mcp')
    assert.equal(inertPreview.connection.dependsOnSettings, true)

    // Local validation rejects invalid packages before any network call.
    const badInputs = [
        ['empty', '   '],
        ['non-json', '{not json'],
        ['array', '[]'],
        ['oversize', JSON.stringify(samplePackageObject({ description: 'x'.repeat(extensionFileMaxBytes) }))],
        ['nul byte', JSON.stringify(samplePackageObject({ description: 'a\0b' }))],
        ['lone surrogate', `${JSON.stringify(samplePackageObject()).slice(0, -2)}\ud800"}`],
        ['version 1', JSON.stringify({ ...samplePackageObject(), version: 1 })],
        ['bot file', JSON.stringify({ version: 1, name: 'Bot', instructions: 'Hello' })],
        [
            'bot part',
            JSON.stringify(
                samplePackageObject({
                    settings: [],
                    contents: [{ kind: 'bot', name: 'Helper' }],
                }),
            ),
        ],
        [
            'unknown kind',
            JSON.stringify(
                samplePackageObject({
                    settings: [],
                    contents: [{ kind: 'skill', name: 'Run code' }],
                }),
            ),
        ],
        [
            'unknown top-level key',
            JSON.stringify({ ...samplePackageObject(), secret: 'leaked' }),
        ],
        [
            'unknown recipe key (headerValue)',
            JSON.stringify(
                samplePackageObject({
                    contents: [{ ...samplePackageObject().contents[0], headerValue: 'Bearer raw' }],
                }),
            ),
        ],
        [
            'secret setting default',
            JSON.stringify(
                samplePackageObject({
                    settings: [
                        { key: 'token', label: 'API key', type: 'secret', default: 'hardcoded' },
                    ],
                }),
            ),
        ],
        [
            'prototype key',
            '{"version":2,"id":"sample.proto","name":"Proto","__proto__":{"polluted":true},"contents":[{"kind":"rule","name":"R","checkpoint":"before_tool","effect":"ask","conditions":[]}]}',
        ],
        [
            'nested prototype key',
            '{"version":2,"id":"sample.proto","name":"Proto","contents":[{"kind":"theme","theme":{"constructor":{"polluted":true}}}]}',
        ],
        [
            'excessive nesting',
            JSON.stringify({
                version: 2,
                id: 'sample.deep',
                name: 'Deep',
                contents: [
                    {
                        kind: 'theme',
                        theme: Array.from({ length: 16 }).reduce((acc) => ({ a: acc }), { leaf: 1 }),
                    },
                ],
            }),
        ],
        ['empty contents', JSON.stringify(samplePackageObject({ settings: [], contents: [] }))],
        ['a skill with no words', JSON.stringify(samplePackageObject({ contents: [{ kind: 'skill', document: ' ' }] }))],
        ['a skill with an unknown field', JSON.stringify(samplePackageObject({
            contents: [{ kind: 'skill', document: 'Words.', script: 'x' }],
        }))],
        ['too many skills', JSON.stringify(samplePackageObject({
            contents: Array.from({ length: 21 }, () => ({ kind: 'skill', document: 'Words.' })),
        }))],
    ]
    for (const [label, payload] of badInputs) {
        assert.throws(
            () => validateExtensionText(payload),
            (error) => error instanceof ExtensionProblem && !error.message.includes('hardcoded'),
            label,
        )
    }
    assert.equal(({}).polluted, undefined)

    // Wire response projectors reject secret-like fields, leaked secrets in filledSettings, and bad URLs.
    assert.throws(
        () => readExtensionSummary({ ...wireSummary(), apiKey: 'leaked' }),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionSummary({
                ...wireSummary(),
                connection: { ...wireSummary().connection, headerValue: secretHeaderValue },
            }),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionSummary({
                ...wireSummary(),
                connection: { ...wireSummary().connection, headerTemplate: 'Bearer {token}' },
            }),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionSummary({
                ...wireSummary(),
                filledSettings: { token: secretSettingValue },
            }),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionSummary({
                ...wireSummary(),
                filledSettings: { undeclared: 'value' },
            }),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionPreview(
                wirePreview({
                    parts: wireParts({
                        settings: [{ key: 'token', label: 'API key', type: 'secret', default: 'nope' }],
                    }),
                }),
                'rev-2',
            ),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionPreview(
                wirePreview({
                    connection: { ...wirePreview().connection, url: 'javascript:alert(1)' },
                }),
                'rev-3',
            ),
        ExtensionProblem,
    )
    assert.throws(
        () =>
            readExtensionSummary({
                ...wireSummary(),
                connection: { ...wireSummary().connection, connectionId: null, status: 'ready' },
            }),
        ExtensionProblem,
    )

    // Strict UTF-8 decoder rejects invalid bytes and oversize payloads.
    assert.throws(() => decodeExtensionFileBytes(new Uint8Array([0xc3, 0x28])), ExtensionProblem)
    assert.throws(
        () => decodeExtensionFileBytes(new Uint8Array(extensionFileMaxBytes + 1)),
        ExtensionProblem,
    )
})

test('connectExtension protects secrets in validation, errors, and device storage', async () => {
    // Local validation rejects invalid connect inputs without echoing secret values.
    assert.throws(
        () => connectExtensionBodyOf({ url: 'https://evil.test/mcp' }),
        /comes from the extension file/,
    )
    assert.throws(
        () => connectExtensionBodyOf({ acceptLocalAddress: 'true' }),
        /local or non-HTTPS/,
    )
    assert.throws(
        () => connectExtensionBodyOf({ headerValue: `${secretHeaderValue}\r\nX-Injected: 1` }),
        (error) => error instanceof ExtensionProblem && !error.message.includes(secretHeaderValue),
    )
    assert.throws(
        () => connectExtensionBodyOf({ headerValue: 'x'.repeat(extensionSecretMaxLength + 1) }),
        ExtensionProblem,
    )
    assert.throws(
        () => connectExtensionBodyOf({ settings: { token: `${secretSettingValue}\n` } }),
        (error) => error instanceof ExtensionProblem && !error.message.includes(secretSettingValue),
    )
    assert.throws(
        () => connectExtensionBodyOf({ settings: { Bad_Key: 'abc' } }),
        ExtensionProblem,
    )
    assert.throws(
        () => connectExtensionBodyOf({ settings: JSON.parse('{"__proto__":"polluted"}') }),
        ExtensionProblem,
    )
    assert.deepEqual(connectExtensionBodyOf({}), { acceptLocalAddress: false })

    // Server refusals on connectExtension never echo secrets or arbitrary server/proxy text.
    const responses = [
        () => problem(400, `Remote rejected ${secretHeaderValue} and ${secretSettingValue}`),
        () => problem(400, 'Check the connection settings and confirm any local address.'),
        () => problem(400, 'Already connected.'),
        () => problem(400, 'Tool connections are turned off on this server.'),
        () => problem(401, `Unauthorized ${secretHeaderValue}`),
        () => problem(403, `Forbidden ${secretSettingValue}`),
        () => problem(404, `Missing ${secretSettingValue}`),
        () => problem(409, `Conflict ${secretHeaderValue}`),
        () => problem(500, `Crash ${secretSettingValue}`),
        () => problem(503, `Down ${secretHeaderValue}`),
    ]
    let index = 0
    const store = memoryStore()
    const { request, calls } = await signedIn(
        {
            [`POST ${extensionsBase}/${ids.extension}/connection`]: () => responses[index++](),
        },
        { mode: 'device', store },
    )

    const expected = [
        [400, 'The server refused the request.'],
        [400, 'Check the connection settings and confirm any local address.'],
        [400, 'Already connected.'],
        [400, 'Tool connections are turned off on this server.'],
        [401, 'Sign in before continuing.'],
        [403, 'Only owners and admins of this space can manage extensions.'],
        [404, 'That extension or space is no longer available.'],
        [409, 'That extension changed while connecting. Reload and try again.'],
        [500, 'The server refused the request.'],
        [503, 'The server cannot connect this extension right now.'],
    ]

    for (const [status, message] of expected) {
        await assert.rejects(
            request('connectExtension', {
                ...scope,
                extension: ids.extension,
                acceptLocalAddress: true,
                headerValue: secretHeaderValue,
                settings: { token: secretSettingValue },
            }),
            (error) => {
                assert.ok(error instanceof ApiError)
                assert.equal(error.status, status)
                assert.equal(error.message, message)
                assert.equal(error.message.includes(secretHeaderValue), false)
                assert.equal(error.message.includes(secretSettingValue), false)
                return true
            },
        )
    }
    // Exactly one request per attempt — zero retries across all statuses.
    assert.equal(calls.length, expected.length)
    assert.equal(calls[0].headers.get('authorization'), 'Bearer native-access')
    assert.equal(await store.get('extension:token'), null)
})

test('space bounds and session changes block cross-space leaks, stale reviews, and in-flight races', async () => {
    const rawPackage = JSON.stringify(samplePackageObject())
    let releaseConnect
    let connectStarted
    const started = new Promise((resolve) => {
        connectStarted = resolve
    })

    const { request, calls } = await signedIn({
        [`GET ${extensionsBase}`]: () => Response.json([]),
        [`POST ${extensionsBase}/preview`]: () => Response.json(wirePreview()),
        [`GET /api/spaces/${ids.otherSpace}/bots`]: () => Response.json([]),
        [`POST ${extensionsBase}/${ids.extension}/connection`]: () =>
            new Promise((resolve) => {
                connectStarted()
                releaseConnect = () => resolve(Response.json(wireConnectedSummary()))
            }),
    })

    // Enter active space via list.
    await request('extensions', scope)
    const preview = await request('previewExtension', { ...scope, package: rawPackage })
    const before = calls.length

    // Stale views from otherSpace cannot run any of the 5 extension actions or switch the active space.
    for (const [action, extra] of [
        ['extensions', {}],
        ['previewExtension', { package: rawPackage }],
        ['importExtension', { reviewId: preview.reviewId, confirmed: true }],
        ['connectExtension', { extension: ids.extension }],
        ['removeExtension', { extension: ids.extension }],
    ]) {
        await assert.rejects(
            request(action, { ...otherScope, ...extra }),
            /belongs to another space/,
            action,
        )
    }
    // Wrong account is also blocked with zero network calls.
    await assert.rejects(
        request('extensions', { account: 'stranger@example.com', space: ids.space }),
        /another account/,
    )
    assert.equal(calls.length, before)

    // Switching space via a navigation action clears the staged review from the first space.
    await request('bots', otherScope)
    await assert.rejects(
        request('importExtension', { ...otherScope, reviewId: preview.reviewId, confirmed: true }),
        /Preview the extension file again/,
    )

    // Return to primary space, start an in-flight connect, then sign out mid-flight.
    await request('bots', { ...scope, space: ids.space }).catch(() => {})
    // Re-enter primary space cleanly via bots mock:
    const race = await signedIn({
        [`GET ${extensionsBase}`]: () => Response.json([]),
        [`POST ${extensionsBase}/${ids.extension}/connection`]: () =>
            new Promise((resolve) => {
                connectStarted()
                releaseConnect = () => resolve(Response.json(wireConnectedSummary()))
            }),
    })
    await race.request('extensions', scope)
    const pending = race.request('connectExtension', {
        ...scope,
        extension: ids.extension,
        settings: { token: secretSettingValue },
    })
    await started
    await race.request('logout')
    releaseConnect()
    await assert.rejects(pending, /The session changed\. Try again\./)
})

test('extension actions never retry on server errors, network errors, redirects, or timeouts', async () => {
    const rawPackage = JSON.stringify(samplePackageObject())
    let mode = '500'
    let attempts = 0

    const { request } = await signedIn(
        async (route, init) => {
            attempts += 1
            if (mode === '500') return problem(500, 'Server error')
            if (mode === '503') return problem(503, 'Unavailable')
            if (mode === 'network') throw new TypeError('Failed to fetch')
            if (mode === 'redirect') return new Response(null, { status: 302, headers: { location: 'https://evil.test' } })
            if (mode === 'timeout') {
                return new Promise((_, reject) => {
                    init.signal.addEventListener('abort', () => {
                        const err = new Error('aborted')
                        err.name = 'AbortError'
                        reject(err)
                    })
                })
            }
            if (route === `POST ${extensionsBase}/preview`) return Response.json(wirePreview())
            return problem(500, 'Unexpected')
        },
        { timeoutMs: 25 },
    )

    for (const nextMode of ['500', '503', 'network', 'redirect', 'timeout']) {
        mode = nextMode
        attempts = 0
        await assert.rejects(request('extensions', scope))
        assert.equal(attempts, 1, `extensions should not retry on ${nextMode}`)

        attempts = 0
        await assert.rejects(request('previewExtension', { ...scope, package: rawPackage }))
        assert.equal(attempts, 1, `previewExtension should not retry on ${nextMode}`)

        attempts = 0
        await assert.rejects(
            request('connectExtension', { ...scope, extension: ids.extension, settings: { token: secretSettingValue } }),
        )
        assert.equal(attempts, 1, `connectExtension should not retry on ${nextMode}`)

        attempts = 0
        await assert.rejects(request('removeExtension', { ...scope, extension: ids.extension }))
        assert.equal(attempts, 1, `removeExtension should not retry on ${nextMode}`)
    }

    // Also verify importExtension sends exactly 1 request and does not retry on 503.
    mode = 'preview-ok'
    const preview = await request('previewExtension', { ...scope, package: rawPackage })
    mode = '503'
    attempts = 0
    await assert.rejects(
        request('importExtension', { ...scope, reviewId: preview.reviewId, confirmed: true }),
    )
    assert.equal(attempts, 1)
    // And after the failed import, the reviewId was already consumed so a retry requires re-preview.
    await assert.rejects(
        request('importExtension', { ...scope, reviewId: preview.reviewId, confirmed: true }),
        /Preview the extension file again/,
    )
    assert.equal(attempts, 1)
})

test('generic 403, 404, and 409 refusals map cleanly for member and admin extension actions', async () => {
    const rawPackage = JSON.stringify(samplePackageObject())
    const { request } = await signedIn(
        {
            [`GET ${extensionsBase}`]: () => problem(403, 'Forbidden'),
            [`POST ${extensionsBase}/preview`]: () => problem(403, 'Forbidden'),
            [`DELETE ${extensionsBase}/${ids.extension}`]: () => problem(409, 'Conflict'),
        },
        { role: 'member' },
    )

    await assert.rejects(
        request('extensions', scope),
        (error) => error instanceof ApiError && error.status === 403 && /cannot view extensions/.test(error.message),
    )
    await assert.rejects(
        request('previewExtension', { ...scope, package: rawPackage }),
        (error) =>
            error instanceof ApiError && error.status === 403 && /Only owners and admins/.test(error.message),
    )
    await assert.rejects(
        request('removeExtension', { ...scope, extension: ids.extension }),
        (error) =>
            error instanceof ApiError &&
            error.status === 409 &&
            /changed while removing/.test(error.message),
    )
})

test('leaving extension review forgets the package and late responses cannot replace another review', async () => {
    const raw = JSON.stringify(samplePackageObject())
    const started = Promise.withResolvers()
    const late = Promise.withResolvers()
    let previews = 0
    const { request, calls } = await signedIn({
        [`POST ${extensionsBase}/preview`]: async () => {
            if (++previews === 2) {
                started.resolve()
                await late.promise
            }
            return Response.json(wirePreview())
        },
        [`POST ${extensionsBase}`]: () => Response.json(wireSummary()),
    })
    const first = new AbortController()
    const preview = await request('previewExtension', { ...scope, package: raw, signal: first.signal })
    first.abort()
    await assert.rejects(
        request('importExtension', { ...scope, reviewId: preview.reviewId, confirmed: true }),
        /Preview the extension file again/,
    )
    const second = new AbortController()
    const pending = request('previewExtension', { ...scope, package: raw, signal: second.signal })
    await started.promise
    second.abort()
    const next = await request('previewExtension', { ...scope, package: raw })
    late.resolve()
    assert.equal(await pending, null)
    await request('importExtension', { ...scope, reviewId: next.reviewId, confirmed: true })
    assert.equal(calls.filter(call => call.route === `POST ${extensionsBase}`).length, 1)
})

test('a file picked after leaving the extension form is released without a preview request', async () => {
    const controller = new AbortController()
    let released = false
    const { request, calls } = await signedIn({}, {
        files: {
            async pick() {
                controller.abort()
                return {
                    ...bytesHandle({ localId: 'sample', name: 'sample.json', bytes: encodeUtf8('{}') }),
                    release() { released = true },
                }
            },
        },
    })
    assert.equal(await request('previewExtension', { ...scope, source: 'file', signal: controller.signal }), null)
    assert.equal(released, true)
    assert.equal(calls.length, 0)
})
