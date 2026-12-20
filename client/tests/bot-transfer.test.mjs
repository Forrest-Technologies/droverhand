import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import {
    botExportFileName,
    botFileMaxBytes,
    botFileMaxDescriptionLength,
    botFileMaxInstructionsLength,
    botFileMaxNameLength,
    botFileMaxSuggestedModelLength,
    BotTransferProblem,
    decodeBotFileBytes,
    encodeUtf8,
    readBotFile,
    readImportedBot,
    validateBotFileText,
} from '../src/botTransfer.ts'
import { botTransferActions } from '../src/botTransferHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    bot: '11111111-1111-4111-8111-111111111111',
    importedBot: '22222222-2222-4222-8222-222222222222',
    connection: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
}
const botsBase = `/api/spaces/${ids.space}/bots`
const scope = { account: 'owner@example.com', space: ids.space }
const otherScope = { account: 'owner@example.com', space: ids.otherSpace }

function sampleBotFile(overrides = {}) {
    return {
        version: 1,
        name: 'Portable',
        description: 'purpose',
        instructions: 'hello\u202eworld',
        suggestedModel: 'local',
        ...overrides,
    }
}

function samplePreview(overrides = {}) {
    return {
        name: 'Portable',
        description: 'purpose',
        instructions: 'hello[U+202E]world',
        hiddenCharacters: 1,
        modelConnection: 'Model',
        model: 'local',
        ...overrides,
    }
}

function sampleBotSummary(overrides = {}) {
    return {
        id: ids.importedBot,
        name: 'Portable',
        handle: 'portable',
        instructions: 'hello\u202eworld',
        modelConnectionId: ids.connection,
        model: 'local',
        status: 'paused',
        parentBotId: null,
        avatar: {
            emoji: null,
            fileId: null,
            sheetFileId: null,
            sheet: null,
            liveFace: false,
        },
        madeByBotId: null,
        ...overrides,
    }
}

function problem(status, title, refusal) {
    return Response.json(
        refusal ? { title, refusal } : { title },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

function sessionPayload(role = 'admin') {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role },
        ],
    }
}

async function signedIn(routes, extras = {}) {
    const calls = []
    const saved = []
    const picks = []
    const files = 'files' in extras
        ? extras.files
        : {
              pick: async (request) => {
                  picks.push(request)
                  return extras.pickResult ?? null
              },
              save: async (file) => {
                  saved.push(file)
              },
          }
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        files,
        async fetch(url, init) {
            const parsed = new URL(url)
            const path = parsed.pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json(sessionPayload(extras.role ?? 'admin'))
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
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls, saved, picks }
}

test('the three registered actions match the v1 OpenAPI contract and actual Python routes', async () => {
    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const pyRoutes = readFileSync(new URL('../../backend/drover/bots/routes.py', import.meta.url), 'utf8')
    const pyTransfer = readFileSync(new URL('../../backend/drover/bots/transfer.py', import.meta.url), 'utf8')

    const contractRoutes = [
        `/api/spaces/{spaceId}/bots/{botId}/export`,
        `/api/spaces/{spaceId}/bots/import/preview`,
        `/api/spaces/{spaceId}/bots/import`,
    ].flatMap((path) =>
        Object.entries(contract.paths[path]).map(([method, op]) => ({
            route: `${method.toUpperCase()} ${path.replace('{spaceId}', ids.space).replace('{botId}', ids.bot)}`,
            operationId: op.operationId,
        })),
    )
    assert.deepEqual(
        contractRoutes.map((item) => item.operationId).sort(),
        ['ExportBot', 'ImportBot', 'PreviewBotImport'],
    )

    // Verify actual Python route decorators, admin guards, paused creation, and exact bounds.
    assert.match(pyRoutes, /prefix="\/api\/spaces\/\{space_id:uuid\}\/bots"/)
    assert.match(pyRoutes, /@router\.get\("\/\{bot_id:uuid\}\/export"\)/)
    assert.match(pyRoutes, /@router\.post\("\/import\/preview"\)/)
    assert.match(pyRoutes, /@router\.post\("\/import", status_code=201\)/)
    assert.match(pyRoutes, /paused=True/)
    assert.match(pyTransfer, /256 \* 1024/)
    assert.match(pyTransfer, /max_length=32000/)
    assert.match(pyTransfer, /max_length=2000/)
    assert.match(pyTransfer, /max_length=200/)

    for (const action of botTransferActions) assert.ok(implementedActions.includes(action))
    assert.deepEqual([...botTransferActions], ['exportBot', 'previewBotImport', 'importBot'])

    const fileJson = JSON.stringify(sampleBotFile())
    const { request, calls, saved } = await signedIn({
        [`GET ${botsBase}/${ids.bot}/export`]: () => Response.json(sampleBotFile()),
        [`POST ${botsBase}/import/preview`]: () => Response.json(samplePreview()),
        [`POST ${botsBase}/import`]: () =>
            Response.json(sampleBotSummary(), {
                status: 201,
                headers: { location: `${botsBase}/${ids.importedBot}` },
            }),
    })

    const receipt = await request('exportBot', { ...scope, bot: ids.bot, handle: 'portable' })
    assert.deepEqual(receipt, {
        fileName: 'portable.bot.json',
        botName: 'Portable',
        receipt: 'Saved portable.bot.json.',
    })
    assert.equal(saved.length, 1)
    assert.equal(saved[0].name, 'portable.bot.json')
    assert.equal(saved[0].contentType, 'application/json')

    const preview = await request('previewBotImport', { ...scope, file: fileJson })
    assert.equal(preview.name, 'Portable')
    assert.equal(preview.description, 'purpose')
    assert.equal(preview.instructions, 'hello[U+202E]world')
    assert.equal(preview.hiddenCharacters, 1)
    assert.equal(preview.modelConnection, 'Model')
    assert.equal(preview.model, 'local')
    assert.equal(preview.canImport, true)
    assert.equal(typeof preview.reviewId, 'string')
    assert.equal('fileName' in preview, false)

    const imported = await request('importBot', {
        ...scope,
        reviewId: preview.reviewId,
        confirmed: true,
    })
    assert.deepEqual(imported, {
        id: ids.importedBot,
        name: 'Portable',
        handle: 'portable',
        status: 'paused',
        model: 'local',
    })

    assert.deepEqual(
        calls.map((entry) => entry.route).sort(),
        contractRoutes.map((item) => item.route).sort(),
    )
    assert.deepEqual(calls[1].body, { file: fileJson })
    assert.deepEqual(calls[2].body, { file: fileJson })
    assert.deepEqual(
        Object.keys(JSON.parse(new TextDecoder().decode(saved[0].bytes))).sort(),
        Object.keys(contract.components.schemas.BotFile.properties).sort(),
    )
})

test('exportBot round-trips through files.save and files.pick into importBot', async () => {
    let savedFile = null
    let released = 0
    const { request, calls, picks } = await signedIn(
        {
            [`GET ${botsBase}/${ids.bot}/export`]: () => Response.json(sampleBotFile()),
            [`POST ${botsBase}/import/preview`]: () => Response.json(samplePreview()),
            [`POST ${botsBase}/import`]: () => Response.json(sampleBotSummary(), { status: 201 }),
        },
        {
            files: {
                pick: async (req) => {
                    picks.push(req)
                    const handle = bytesHandle({
                        localId: 'picked-bot',
                        name: savedFile.name,
                        bytes: savedFile.bytes,
                        contentType: savedFile.contentType,
                    })
                    const originalRelease = handle.release
                    handle.release = () => {
                        released += 1
                        return originalRelease()
                    }
                    return handle
                },
                save: async (file) => {
                    savedFile = file
                },
            },
        },
    )

    const receipt = await request('exportBot', { ...scope, bot: ids.bot, handle: 'helper-bot' })
    assert.equal(receipt.fileName, 'helper-bot.bot.json')
    assert.equal(JSON.stringify(receipt).includes('hello'), false)

    const preview = await request('previewBotImport', { ...scope, source: 'file', ticket: 7 })
    assert.deepEqual(picks, [{ ticket: 7, purpose: 'attachment' }])
    assert.equal(released, 1)
    assert.equal(preview.fileName, 'helper-bot.bot.json')
    assert.equal(preview.hiddenCharacters, 1)
    assert.equal(preview.canImport, true)

    const confirmed = { ...scope, reviewId: preview.reviewId, confirmed: true }
    const first = request('importBot', confirmed)
    await assert.rejects(request('importBot', confirmed), BotTransferProblem)
    const imported = await first
    assert.equal(imported.id, ids.importedBot)
    assert.equal(imported.status, 'paused')
    assert.deepEqual(JSON.parse(calls[1].body.file), sampleBotFile())
    assert.equal(calls[2].body.file, calls[1].body.file)

    // Consuming a review prevents accidental duplicate imports on double-click.
    await assert.rejects(
        request('importBot', { ...scope, reviewId: preview.reviewId, confirmed: true }),
        BotTransferProblem,
    )
    assert.equal(calls.length, 3)
})

test('exportBot sanitizes filenames, enforces the strict allowlist, and checks host save support', async () => {
    assert.equal(botExportFileName('../etc/passwd', 'Scout'), 'etc-passwd.bot.json')
    assert.equal(botExportFileName('  My Bot!! ', 'Scout'), 'my-bot.bot.json')
    assert.equal(botExportFileName(undefined, 'Field Scout'), 'field-scout.bot.json')
    assert.equal(botExportFileName(undefined, '!!!'), 'bot.bot.json')

    const noSave = await signedIn(
        { [`GET ${botsBase}/${ids.bot}/export`]: () => Response.json(sampleBotFile()) },
        { files: { pick: async () => null } },
    )
    await assert.rejects(
        noSave.request('exportBot', { ...scope, bot: ids.bot }),
        /cannot save a bot file/,
    )
    assert.equal(noSave.calls.length, 0)

    // A server response carrying unexpected fields (secrets, grants, sandbox, memory) never writes to disk.
    for (const leaked of [
        { grants: [] },
        { apiKey: 'sk-live-secret-value' },
        { secret: 'do-not-write' },
        { sandboxSettings: { network: 'open' } },
        { memorySettings: { enabled: true } },
    ]) {
        const { request, saved } = await signedIn({
            [`GET ${botsBase}/${ids.bot}/export`]: () => Response.json({ ...sampleBotFile(), ...leaked }),
        })
        await assert.rejects(
            request('exportBot', { ...scope, bot: ids.bot }),
            (error) => {
                assert.ok(error instanceof BotTransferProblem)
                assert.equal(error.message.includes('sk-live-secret-value'), false)
                assert.equal(error.message.includes('do-not-write'), false)
                return true
            },
        )
        assert.equal(saved.length, 0)
    }

    // Invalid bot UUID sends nothing.
    const invalid = await signedIn({})
    await assert.rejects(invalid.request('exportBot', { ...scope, bot: 'not-a-uuid' }), /Choose a bot/)
    await assert.rejects(
        invalid.request('exportBot', { ...scope, bot: '00000000-0000-0000-0000-000000000000' }),
        /Choose a bot/,
    )
    assert.equal(invalid.calls.length, 0)
})

test('previewBotImport enforces file port cancellation, problems, streaming 256 KB cap, UTF-8, and handle release', async () => {
    // Cancellation returns null without hitting the server.
    const cancelled = await signedIn({}, { pickResult: null })
    assert.equal(await cancelled.request('previewBotImport', { ...scope, source: 'file' }), null)
    assert.equal(cancelled.calls.length, 0)

    // Picker problem throws BotTransferProblem without hitting the server.
    const problemPick = await signedIn({}, { pickResult: { problem: 'Picker denied.' } })
    await assert.rejects(
        problemPick.request('previewBotImport', { ...scope, source: 'file' }),
        /Picker denied/,
    )
    assert.equal(problemPick.calls.length, 0)

    // Missing pick port fails closed.
    const noPick = await signedIn({}, { files: undefined })
    await assert.rejects(
        noPick.request('previewBotImport', { ...scope, source: 'file' }),
        /cannot choose a bot file/,
    )
    assert.equal(noPick.calls.length, 0)

    // Declared size > 256 KB refuses BEFORE reading and still releases the handle.
    let declaredRead = 0
    let declaredReleased = 0
    const declaredOversize = {
        localId: 'too-big-declared',
        name: 'huge.bot.json',
        size: botFileMaxBytes + 1,
        async *read() {
            declaredRead += 1
            yield new Uint8Array([123, 125])
        },
        release() {
            declaredReleased += 1
        },
    }
    const { request: req1, calls: calls1 } = await signedIn({})
    await assert.rejects(
        req1('previewBotImport', { ...scope, handle: declaredOversize }),
        /256 KB/,
    )
    assert.equal(declaredRead, 0)
    assert.equal(declaredReleased, 1)
    assert.equal(calls1.length, 0)

    // Unknown declared size (0) that streams > 256 KB aborts mid-stream and releases handle.
    let streamReleased = 0
    const streamedOversize = {
        localId: 'too-big-stream',
        name: 'stream.bot.json',
        size: 0,
        async *read() {
            yield new Uint8Array(200 * 1024).fill(32)
            yield new Uint8Array(100 * 1024).fill(32)
        },
        release() {
            streamReleased += 1
        },
    }
    await assert.rejects(
        req1('previewBotImport', { ...scope, handle: streamedOversize }),
        /256 KB/,
    )
    assert.equal(streamReleased, 1)
    assert.equal(calls1.length, 0)

    // Invalid UTF-8 binary file refuses locally and releases handle.
    let binaryReleased = 0
    const binaryHandle = bytesHandle({
        name: 'picture.png',
        bytes: new Uint8Array([0xff, 0xfe, 0x00, 0x01]),
    })
    const origRelease = binaryHandle.release
    binaryHandle.release = () => {
        binaryReleased += 1
        return origRelease()
    }
    await assert.rejects(
        req1('previewBotImport', { ...scope, handle: binaryHandle }),
        /valid UTF-8/,
    )
    assert.equal(binaryReleased, 1)
    assert.equal(calls1.length, 0)
})

test('import validation enforces limits, strict allowlist, extension refusal, and never echoes secrets', async () => {
    const { request, calls } = await signedIn({})
    const secretMarker = 'sk-secret-never-echo-999'

    const badPayloads = [
        ['empty', '   '],
        ['malformed JSON', `not-json ${secretMarker}`],
        ['extension file', JSON.stringify({ version: 2, id: 'sample.ext', name: 'Ext', contents: [] })],
        ['extra secret field', JSON.stringify({ ...sampleBotFile(), apiKey: secretMarker })],
        ['extra grants field', JSON.stringify({ ...sampleBotFile(), grants: [{ tool: 'shell', grant: 'allow' }] })],
        ['extra sandbox field', JSON.stringify({ ...sampleBotFile(), sandboxPolicy: 'private' })],
        ['wrong version number', JSON.stringify({ ...sampleBotFile({ version: 2 }) })],
        ['string version', JSON.stringify({ ...sampleBotFile({ version: '1' }) })],
        ['blank name', JSON.stringify(sampleBotFile({ name: '   ' }))],
        ['name > 200', JSON.stringify(sampleBotFile({ name: 'a'.repeat(botFileMaxNameLength + 1) }))],
        ['description > 2000', JSON.stringify(sampleBotFile({ description: 'a'.repeat(botFileMaxDescriptionLength + 1) }))],
        ['null description', JSON.stringify(sampleBotFile({ description: null }))],
        ['instructions > 32000', JSON.stringify(sampleBotFile({ instructions: 'a'.repeat(botFileMaxInstructionsLength + 1) }))],
        ['suggestedModel > 200', JSON.stringify(sampleBotFile({ suggestedModel: 'a'.repeat(botFileMaxSuggestedModelLength + 1) }))],
        ['escaped NUL in instructions', JSON.stringify(sampleBotFile({ instructions: 'hi\u0000there' }))],
        ['raw UTF-8 > 256 KB', JSON.stringify(sampleBotFile()) + ' '.repeat(botFileMaxBytes)],
    ]

    for (const [label, payload] of badPayloads) {
        await assert.rejects(
            request('previewBotImport', { ...scope, file: payload }),
            (error) => {
                assert.ok(error instanceof BotTransferProblem, label)
                assert.equal(error.message.includes(secretMarker), false, label)
                return true
            },
            label,
        )
    }

    // Remote URLs, both text+file, invalid source, or missing input are refused locally.
    await assert.rejects(
        request('previewBotImport', { ...scope, url: 'https://evil.example/bot.json' }),
        /web address/,
    )
    await assert.rejects(
        request('importBot', { ...scope, url: 'https://evil.example/bot.json', confirmed: true, reviewId: 'x' }),
        /web address/,
    )
    await assert.rejects(
        request('previewBotImport', { ...scope, file: JSON.stringify(sampleBotFile()), source: 'file' }),
        /not both/,
    )
    await assert.rejects(
        request('previewBotImport', { ...scope, source: 'remote' }),
        /'text' or 'file'/,
    )
    await assert.rejects(
        request('previewBotImport', { ...scope }),
        /Choose a bot file or paste/,
    )

    assert.equal(calls.length, 0)

    // Minimal valid BotFile with omitted optional description & suggestedModel is accepted.
    const minimal = JSON.stringify({ version: 1, name: '  Scout  ', instructions: '' })
    assert.equal(validateBotFileText(minimal), minimal)
})

test('importBot requires preview, explicit confirmation, unchanged text, available model, and paused status', async () => {
    const fileJson = JSON.stringify(sampleBotFile())
    const { request, calls } = await signedIn({
        [`POST ${botsBase}/import/preview`]: () => Response.json(samplePreview()),
        [`POST ${botsBase}/import`]: () => Response.json(sampleBotSummary({ status: 'active' }), { status: 201 }),
    })

    // Cannot import without preview or confirmation.
    await assert.rejects(request('importBot', { ...scope, file: fileJson }), /confirm/)
    await assert.rejects(request('importBot', { ...scope, confirmed: true }), /Preview/)
    await assert.rejects(
        request('importBot', { ...scope, reviewId: 'unknown', confirmed: true }),
        /Preview/,
    )
    assert.equal(calls.length, 0)

    const preview = await request('previewBotImport', { ...scope, file: fileJson })

    // Editing the file text after preview (even adding one hidden character) refuses before sending.
    const tampered = JSON.stringify(sampleBotFile({ instructions: 'hello\u202e\u200bworld' }))
    await assert.rejects(
        request('importBot', { ...scope, reviewId: preview.reviewId, file: tampered, confirmed: true }),
        /changed/,
    )
    assert.equal(calls.length, 1)

    // A server answer whose status is not 'paused' is rejected.
    await assert.rejects(
        request('importBot', { ...scope, reviewId: preview.reviewId, file: fileJson, confirmed: true }),
        /must start paused/,
    )

    // When the preview reports no available model, importBot refuses locally before POST /import.
    const noModel = await signedIn({
        [`POST ${botsBase}/import/preview`]: () =>
            Response.json(samplePreview({ modelConnection: null, model: null })),
    })
    const unimportable = await noModel.request('previewBotImport', { ...scope, file: fileJson })
    assert.equal(unimportable.canImport, false)
    assert.equal(unimportable.modelConnection, null)
    assert.equal(unimportable.model, null)
    await assert.rejects(
        noModel.request('importBot', { ...scope, reviewId: unimportable.reviewId, confirmed: true }),
        /No model is available/,
    )
    assert.equal(noModel.calls.length, 1)
})

test('permissions and server refusals keep status codes and clear admin messages', async () => {
    const fileJson = JSON.stringify(sampleBotFile())
    const denied = await signedIn(
        {
            [`GET ${botsBase}/${ids.bot}/export`]: () => problem(403, 'Forbidden'),
            [`POST ${botsBase}/import/preview`]: () => problem(403, 'Forbidden'),
            [`POST ${botsBase}/import`]: () => problem(403, 'Forbidden'),
        },
        { role: 'member' },
    )
    await assert.rejects(denied.request('exportBot', { ...scope, bot: ids.bot }), (error) => {
        assert.ok(error instanceof ApiError)
        assert.equal(error.status, 403)
        assert.match(error.message, /owners and admins/i)
        return true
    })
    await assert.rejects(denied.request('previewBotImport', { ...scope, file: fileJson }), (error) => {
        assert.ok(error instanceof ApiError)
        assert.equal(error.status, 403)
        assert.match(error.message, /owners and admins/i)
        return true
    })

    // 404 missing bot and 400 MaxBotsPerSpace keep exact status and reason.
    const failures = await signedIn({
        [`GET ${botsBase}/${ids.bot}/export`]: () => problem(404, 'Not Found'),
        [`POST ${botsBase}/import/preview`]: () => Response.json(samplePreview()),
        [`POST ${botsBase}/import`]: () => problem(400, 'This space may have at most 20 bots.'),
    })
    await assert.rejects(failures.request('exportBot', { ...scope, bot: ids.bot }), (error) => {
        assert.ok(error instanceof ApiError)
        assert.equal(error.status, 404)
        return true
    })
    const preview = await failures.request('previewBotImport', { ...scope, file: fileJson })
    await assert.rejects(
        failures.request('importBot', { ...scope, reviewId: preview.reviewId, confirmed: true }),
        (error) => {
            assert.ok(error instanceof ApiError)
            assert.equal(error.status, 400)
            assert.match(error.message, /at most 20 bots/)
            return true
        },
    )

    // Redirects are refused and never saved.
    const redirected = await signedIn({
        [`GET ${botsBase}/${ids.bot}/export`]: () =>
            new Response(null, { status: 302, headers: { location: 'https://other.example/export' } }),
    })
    await assert.rejects(redirected.request('exportBot', { ...scope, bot: ids.bot }), /redirected/)
    assert.equal(redirected.saved.length, 0)
})

test('tenant isolation: stale cross-space requests never switch space and mid-flight switches fail closed', async () => {
    const fileJson = JSON.stringify(sampleBotFile())
    const { request, calls, saved } = await signedIn({
        [`GET ${botsBase}`]: () => Response.json([]),
        [`POST ${botsBase}/import/preview`]: () => Response.json(samplePreview()),
    })

    // Establish active space as ids.space.
    await request('bots', scope)

    // Stale requests from otherSpace must fail closed with 0 HTTP calls and keep active space on ids.space.
    await assert.rejects(request('exportBot', { ...otherScope, bot: ids.bot }), /another space/)
    await assert.rejects(request('previewBotImport', { ...otherScope, file: fileJson }), /another space/)
    await assert.rejects(
        request('importBot', { ...otherScope, reviewId: 'bot-import-1', confirmed: true }),
        /another space/,
    )
    assert.equal(calls.length, 1)

    // Previewing in ids.space then switching to otherSpace invalidates the staged reviewId.
    const preview = await request('previewBotImport', { ...scope, file: fileJson })
    await request('bots', otherScope).catch(() => {})
    await assert.rejects(
        request('importBot', { ...otherScope, reviewId: preview.reviewId, confirmed: true }),
        /Preview the bot file again/,
    )

    // Switching space while exportBot is in flight never writes to files.save.
    let releaseExport
    const holdExport = new Promise((resolve) => {
        releaseExport = resolve
    })
    const racing = await signedIn({
        [`GET ${botsBase}/${ids.bot}/export`]: async () => {
            await holdExport
            return Response.json(sampleBotFile())
        },
        [`GET /api/spaces/${ids.otherSpace}/bots`]: () => Response.json([]),
    })
    const pendingExport = racing.request('exportBot', { ...scope, bot: ids.bot, handle: 'portable' })
    await racing.request('bots', otherScope)
    releaseExport()
    await assert.rejects(pendingExport, /session changed/)
    assert.equal(racing.saved.length, 0)
    assert.equal(saved.length, 0)
})

test('device mode bearer token refresh works transparently for exportBot', async () => {
    let issued = 0
    let clock = 1_000_000
    const saved = []
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        now: () => clock,
        files: {
            pick: async () => null,
            save: async (file) => {
                saved.push(file)
            },
        },
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') {
                return new Response(null, {
                    status: 204,
                    headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/; Secure' },
                })
            }
            if (path === '/api/sign-in') {
                return Response.json(sessionPayload('owner'), {
                    headers: { 'set-cookie': 'Session=signed; Path=/; Secure' },
                })
            }
            if (path === '/api/native/session' || path === '/api/native/refresh') {
                issued += 1
                return Response.json({
                    accessToken: `access-${issued}`,
                    refreshToken: `refresh-${issued}`,
                    expiresIn: 600,
                })
            }
            if (path === `${botsBase}/${ids.bot}/export`) {
                assert.equal(init.headers.get('authorization'), 'Bearer access-2')
                return Response.json(sampleBotFile())
            }
            throw new Error(`unexpected ${init.method} ${path}`)
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    clock += 600_000
    const receipt = await request('exportBot', { ...scope, bot: ids.bot, handle: 'portable' })
    assert.equal(receipt.fileName, 'portable.bot.json')
    assert.equal(issued, 2)
    assert.equal(saved.length, 1)
})

test('readBotFile and readImportedBot reject malformed server payloads', () => {
    assert.throws(() => readBotFile(null), BotTransferProblem)
    assert.throws(() => readBotFile([]), BotTransferProblem)
    assert.throws(() => readBotFile({ version: 1, name: 'Bot', instructions: 'hi', extra: 1 }), BotTransferProblem)
    assert.throws(() => readImportedBot(null), BotTransferProblem)
    assert.throws(() => readImportedBot({ ...sampleBotSummary(), status: 'active' }), /must start paused/)
    assert.throws(() => readImportedBot({ ...sampleBotSummary(), id: 'not-a-uuid' }), BotTransferProblem)
})

test('UTF-8 encode and strict decode fallback matches TextEncoder/TextDecoder without DOM globals', () => {
    const savedEncoder = globalThis.TextEncoder
    const savedDecoder = globalThis.TextDecoder
    const text = 'Hi café \u202e 🚀'
    const expected = new savedEncoder().encode(text)
    try {
        globalThis.TextEncoder = undefined
        globalThis.TextDecoder = undefined
        const encoded = encodeUtf8(text)
        assert.deepEqual(encoded, expected)
        assert.equal(decodeBotFileBytes(encoded), text)
        // Reject invalid UTF-8 sequences (overlong, stray continuation, surrogate, truncated).
        for (const bad of [
            new Uint8Array([0xc0, 0xaf]),
            new Uint8Array([0x80]),
            new Uint8Array([0xed, 0xa0, 0x80]),
            new Uint8Array([0xf0, 0x9f, 0x9a]),
        ]) {
            assert.throws(() => decodeBotFileBytes(bad), BotTransferProblem)
        }
    } finally {
        globalThis.TextEncoder = savedEncoder
        globalThis.TextDecoder = savedDecoder
    }
})

test('a delayed file preview cannot replace a newer review or be imported instead', async () => {
    const started = Promise.withResolvers()
    const first = Promise.withResolvers()
    const file = JSON.stringify(sampleBotFile({ name: 'Newer' }))
    const { request, calls } = await signedIn({
        [`POST ${botsBase}/import/preview`]: init => {
            if (JSON.parse(init.body).file === file) return Response.json(samplePreview({ name: 'Newer' }))
            started.resolve()
            return first.promise
        },
        [`POST ${botsBase}/import`]: () => Response.json(sampleBotSummary({ name: 'Newer' }), { status: 201 }),
    })
    const stale = request('previewBotImport', { ...scope, file: JSON.stringify(sampleBotFile()) })
    await started.promise
    const review = await request('previewBotImport', { ...scope, file })
    first.resolve(Response.json(samplePreview()))
    assert.equal(await stale, null)
    const bot = await request('importBot', { ...scope, reviewId: review.reviewId, confirmed: true })
    assert.equal(bot.name, 'Newer')
    assert.deepEqual(calls.at(-1).body, { file })
})
