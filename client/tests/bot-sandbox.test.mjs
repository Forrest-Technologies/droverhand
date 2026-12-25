import { firstComputer } from '../src/firstComputer.ts'
import { sandboxChoices, sandboxDraft } from '../src/sandboxDraft.ts'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { StaleDefinition, readBotDetail } from '../src/botDefinition.ts'
import {
    SandboxProblem,
    dropStaged,
    gitLine,
    hostProblem,
    offeredNetworks,
    parseHosts,
    preserveSize,
    readSandboxOptions,
    retiresSandbox,
    sandboxDirty,
    sandboxEditsFromAction,
    screenTools,
    sandboxTools,
    stageTools,
    standingOf,
    validateSandbox,
} from '../src/botSandbox.ts'
import {
    SandboxGrantError,
    botSandboxActions,
    handleBotSandbox,
    loadSandboxEditor,
    retrySandboxGrants,
    saveSandboxEditor,
} from '../src/botSandboxHandlers.ts'
import { readBotTools } from '../src/botToolGrants.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    other: '12121212-1212-4121-8121-121212121212',
    connection: '22222222-2222-4222-8222-222222222222',
    run: '33333333-3333-4333-8333-333333333333',
    read: '34343434-3434-4343-8343-343434343434',
    write: '35353535-3535-4353-8353-353535353535',
    list: '36363636-3636-4363-8363-363636363636',
    share: '37373737-3737-4373-8373-373737373737',
    shot: '38383838-3838-4383-8383-383838383838',
    click: '39393939-3939-4393-8393-393939393939',
    type: '3a3a3a3a-3a3a-43a3-83a3-3a3a3a3a3a3a',
    key: '3b3b3b3b-3b3b-43b3-83b3-3b3b3b3b3b3b',
    scroll: '3c3c3c3c-3c3c-43c3-83c3-3c3c3c3c3c3c',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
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
            size: 'custom',
            cpu: 3,
            memoryMb: 3072,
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

function saved(overrides) {
    return readBotDetail(detail(overrides))
}

function options(overrides = {}) {
    return {
        available: true,
        openNetwork: true,
        maxIdleMinutes: 60,
        desktop: true,
        networks: ['off', 'allowlist', 'open'],
        pauseKeepsProcesses: true,
        sizes: [
            { name: 'small', label: 'Small (1 core, 1 GB)', cpu: 1, memoryMb: 1024 },
            { name: 'standard', label: 'Standard (2 cores, 2 GB)', cpu: 2, memoryMb: 2048 },
        ],
        maxCpu: 4,
        maxMemoryMb: 4096,
        customSize: true,
        ...overrides,
    }
}

function locks(overrides = {}) {
    return {
        memoryChangeable: true,
        memoryEnabled: false,
        sandboxChangeable: true,
        sandboxPolicy: 'none',
        sandboxNetwork: 'off',
        sandboxDesktop: false,
        limitsChangeable: true,
        ...overrides,
    }
}

function tool(overrides = {}) {
    return {
        toolId: ids.run,
        name: 'sandbox.run',
        title: 'Run a command',
        description: 'Runs a command.',
        source: 'builtin',
        connectionId: null,
        connectionName: null,
        sensitivity: 'write',
        grant: 'off',
        ceiling: 'allow',
        ceilingBotName: null,
        state: 'available',
        alwaysAsks: false,
        needsReview: false,
        ...overrides,
    }
}

function sandboxCatalog(overrides = {}) {
    const grant = overrides.grant ?? 'off'
    const ceiling = overrides.ceiling ?? 'allow'
    const ceilingBotName = overrides.ceilingBotName ?? null
    return [
        tool({ toolId: ids.run, name: 'sandbox.run', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.read, name: 'sandbox.read_file', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.write, name: 'sandbox.write_file', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.list, name: 'sandbox.list_files', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.share, name: 'sandbox.share_file', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.shot, name: 'computer.screenshot', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.click, name: 'computer.click', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.type, name: 'computer.type', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.key, name: 'computer.key', grant, ceiling, ceilingBotName }),
        tool({ toolId: ids.scroll, name: 'computer.scroll', grant, ceiling, ceilingBotName }),
    ]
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

const definitionPath = `/api/spaces/${ids.space}/bots/${ids.bot}/definition`
const optionsPath = `/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/options`
const toolsPath = `/api/spaces/${ids.space}/bots/${ids.bot}/tools`
const statusPath = `/api/spaces/${ids.space}/bots/${ids.bot}/sandbox`
const gitPath = `/api/spaces/${ids.space}/bots/${ids.bot}/git`
const defaultsPath = `/api/spaces/${ids.space}/bot-defaults`

function defaults() {
    return {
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
    }
}

test('first setup offers only the built-in command on an unused, permitted private computer', () => {
    const setup = { policy: 'none', options: options(), locks: locks(), tools: readBotTools(sandboxCatalog()) }
    assert.deepEqual(firstComputer(setup), { command: ids.run })
    for (const change of [
        { options: options({ available: false }) },
        { options: options({ networks: ['open'] }) },
        { policy: 'subtree' }, { policy: 'private' }, { policy: 'named' },
        { locks: undefined }, { locks: locks({ sandboxChangeable: false }) },
        { tools: [] },
        { tools: [tool({ source: 'connection' })] },
        { tools: [tool({ state: 'missing' })] },
        { tools: [tool({ needsReview: true })] },
        { tools: [tool({ ceiling: 'off' })] },
        { tools: [tool({ grant: 'allow' })] },
        { tools: [tool(), tool({ toolId: ids.read, name: 'sandbox.read_file', grant: 'allow' })] },
    ]) {
        const result = firstComputer({ ...setup, ...change })
        assert.ok(result.notice)
        assert.equal(result.command, undefined)
    }
})

test('host lists split, lowercase, and refuse a scheme or path', () => {
    assert.deepEqual(parseHosts('Example.COM, api.test\nfiles.test'), ['example.com', 'api.test', 'files.test'])
    assert.equal(hostProblem('example.com'), null)
    assert.match(hostProblem('https://example.com'), /no address scheme or path/)
    assert.match(hostProblem('example.com/path'), /no address scheme or path/)
})

test('a sandbox edit keeps a custom size and stages grants without writing them', () => {
    const bot = saved()
    const edits = sandboxEditsFromAction({ network: 'allowlist', allowedHosts: 'Example.COM\napi.test' }, bot)
    assert.equal(edits.sandboxSettings.network, 'allowlist')
    assert.deepEqual(edits.sandboxSettings.allowedHosts, ['example.com', 'api.test'])
    assert.equal(edits.sandboxSettings.size, 'custom')
    assert.equal(edits.sandboxSettings.cpu, 3)
    assert.equal(edits.sandboxSettings.memoryMb, 3072)
    const kept = preserveSize(bot.sandboxSettings, { desktop: true })
    assert.equal(kept.size, 'custom')
    assert.equal(kept.cpu, 3)
    const tools = readBotTools(sandboxCatalog())
    const staged = stageTools(tools, sandboxTools, {})
    assert.equal(staged[ids.run], 'allow')
    assert.equal(standingOf(tools, sandboxTools, staged).standing, 'allowedOnSave')
    assert.equal(sandboxDirty(bot, edits, staged), true)
    assert.deepEqual(dropStaged(staged), {})
    assert.equal(sandboxDirty(bot, {}, {}), false)
})

test('locked, disallowed, and invalid sandbox edits are refused', () => {
    const bot = saved()
    const tight = locks({ sandboxChangeable: false, sandboxPolicy: 'private', sandboxNetwork: 'off', sandboxDesktop: false })
    assert.match(
        validateSandbox(bot, { sandboxPolicy: 'named', sandboxSharedWith: [ids.other] }, tight, options()),
        /shared no more widely/,
    )
    assert.match(validateSandbox(bot, { sandboxSettings: { network: 'open' } }, tight, options()), /network its default allows/)
    assert.match(validateSandbox(bot, { sandboxSettings: { desktop: true } }, tight, options()), /without a screen/)
    const storedOpen = saved({ sandboxSettings: { ...detail().sandboxSettings, network: 'open' } })
    const closed = options({ openNetwork: false, networks: ['off', 'allowlist'] })
    assert.deepEqual(offeredNetworks(closed, 'open'), ['off', 'allowlist', 'open'])
    assert.equal(validateSandbox(storedOpen, {}, undefined, closed), null)
    assert.match(
        validateSandbox(storedOpen, { sandboxSettings: { idleTimeoutMinutes: 10 } }, undefined, closed),
        /open internet/,
    )
    assert.equal(
        validateSandbox(storedOpen, { sandboxSettings: { network: 'allowlist', allowedHosts: ['example.com'] } }, undefined, closed),
        null,
    )
    assert.match(validateSandbox(bot, { sandboxSettings: { idleTimeoutMinutes: 90 } }, undefined, options()), /1 to 60 idle minutes/)
    assert.match(
        validateSandbox(bot, { sandboxSharedWith: [ids.bot], sandboxPolicy: 'named' }, undefined, options()),
        /own sandbox/,
    )
    assert.equal(retiresSandbox(bot, { sandboxSettings: { desktop: true } }), true)
    assert.equal(retiresSandbox(bot, { sandboxPolicy: 'subtree' }), true)
})

test('parent ceilings stage ask, and a parent that forbids every tool is named', () => {
    const asked = readBotTools(sandboxCatalog({ ceiling: 'ask', ceilingBotName: 'Scout' }))
    const staged = stageTools(asked, sandboxTools, {})
    assert.equal(staged[ids.run], 'ask')
    const blocked = readBotTools(sandboxCatalog({ ceiling: 'off', ceilingBotName: 'Scout' }))
    const standing = standingOf(blocked, sandboxTools, {})
    assert.equal(standing.standing, 'parentForbids')
    assert.equal(standing.forbidder, 'Scout')
    assert.deepEqual(stageTools(blocked, sandboxTools, {}), {})
    const screens = standingOf(readBotTools(sandboxCatalog()), screenTools, {})
    assert.equal(screens.action, 'Allow screen tools')
})

test('loading sandbox options, tools, and fail-open status keeps custom size', async () => {
    const stored = detail()
    const http = client(async ({ method, path }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET' && path === definitionPath) return { status: 200, value: stored }
        if (method === 'GET' && path === optionsPath) return { status: 200, value: options() }
        if (method === 'GET' && path === toolsPath) return { status: 200, value: sandboxCatalog() }
        if (method === 'GET' && path === statusPath) throw new ApiError(403, 'Owners and admins of this space change its bots.')
        if (method === 'GET' && path === gitPath) {
            return { status: 200, value: [{ host: 'github', hostName: 'GitHub', login: 'acme', access: 'write', repositories: ['app'] }] }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const loaded = await loadSandboxEditor(http, ids.bot)
    assert.equal(loaded.settings.size, 'custom')
    assert.equal(loaded.settings.cpu, 3)
    assert.equal(loaded.settings.memoryMb, 3072)
    assert.equal(loaded.status, null)
    assert.equal(loaded.gitLine, 'Git: acme (write)')
    assert.equal(loaded.sandboxTools.standing, 'notAllowed')
    const viewed = await handleBotSandbox(http, 'sandbox', { bot: ids.bot })
    assert.equal(viewed.definition.saved.sandboxSettings.size, 'custom')
    assert.equal(gitLine([]), null)
    assert.equal(readSandboxOptions(options()).maxIdleMinutes, 60)
})

test('save writes the definition before grants and keeps the custom size on the wire', async () => {
    const stored = detail()
    const writes = []
    const http = client(async ({ method, path, body }) => {
        if (method === 'GET' && path === definitionPath) return { status: 200, value: stored }
        if (method === 'GET' && path === optionsPath) return { status: 200, value: options() }
        if (method === 'GET' && path === toolsPath) return { status: 200, value: sandboxCatalog() }
        if (method === 'PUT' && path === definitionPath) {
            writes.push({ path, body })
            assert.equal(body.sandboxSettings.size, 'custom')
            assert.equal(body.sandboxSettings.cpu, 3)
            assert.equal(body.sandboxSettings.memoryMb, 3072)
            assert.equal(body.sandboxSettings.network, 'allowlist')
            return {
                status: 200,
                value: detail({
                    sandboxSettings: { ...stored.sandboxSettings, network: 'allowlist', allowedHosts: ['example.com'] },
                }),
            }
        }
        if (method === 'PUT' && path.startsWith(`${toolsPath}/`)) {
            writes.push({ path, body })
            const toolId = path.slice(toolsPath.length + 1)
            const current = sandboxCatalog().find((item) => item.toolId === toolId)
            return { status: 200, value: { ...current, grant: body.grant } }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const savedBot = saved()
    const result = await saveSandboxEditor(http, {
        botId: ids.bot,
        saved: savedBot,
        edits: sandboxEditsFromAction({ network: 'allowlist', allowedHosts: ['example.com'] }, savedBot),
        staged: stageTools(readBotTools(sandboxCatalog()), sandboxTools, {}),
        options: readSandboxOptions(options()),
        tools: readBotTools(sandboxCatalog()),
    })
    assert.equal(result.remaining && Object.keys(result.remaining).length, 0)
    assert.equal(writes[0].path, definitionPath)
    assert.equal(writes.slice(1).every((item) => item.path.startsWith(`${toolsPath}/`)), true)
    assert.equal(writes.length, 6)
})

test('a stale or locked save never writes the definition or a grant', async () => {
    const stored = detail()
    const puts = []
    const http = client(async ({ method, path }) => {
        if (method === 'GET' && path === definitionPath) {
            return { status: 200, value: detail({ sandboxPolicy: 'subtree' }) }
        }
        if (method === 'PUT') {
            puts.push(path)
            return { status: 200, value: stored }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(
        saveSandboxEditor(http, {
            botId: ids.bot,
            saved: saved(),
            edits: { sandboxPolicy: 'named', sandboxSharedWith: [ids.other] },
            staged: {},
            options: readSandboxOptions(options()),
            tools: [],
        }),
        (error) => error instanceof StaleDefinition && error.fields.includes('sandboxPolicy'),
    )
    const locked = client(async ({ method, path }) => {
        if (method === 'PUT') {
            puts.push(path)
            return { status: 200, value: stored }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(
        saveSandboxEditor(locked, {
            botId: ids.bot,
            saved: saved(),
            edits: { sandboxSettings: { network: 'open' } },
            staged: {},
            locks: locks({ sandboxChangeable: false, sandboxPolicy: 'private', sandboxNetwork: 'off' }),
            options: readSandboxOptions(options()),
            tools: [],
        }),
        (error) => error instanceof SandboxProblem && /network its default allows/.test(error.message),
    )
    assert.equal(puts.length, 0)
    assert.equal(locked.calls.length, 0)
})

test('a grant failure after the definition save reports remaining grants and retry finishes them', async () => {
    const stored = detail()
    let failWrite = true
    const puts = []
    const http = client(async ({ method, path, body }) => {
        if (method === 'GET' && path === definitionPath) return { status: 200, value: stored }
        if (method === 'GET' && path === toolsPath) return { status: 200, value: sandboxCatalog() }
        if (method === 'PUT' && path === definitionPath) {
            puts.push(path)
            return { status: 200, value: detail({ sandboxSettings: { ...stored.sandboxSettings, desktop: true } }) }
        }
        if (method === 'PUT' && path.startsWith(`${toolsPath}/`)) {
            puts.push(path)
            if (failWrite && path.endsWith(ids.write)) throw new ApiError(503, 'The server is still starting.')
            const toolId = path.slice(toolsPath.length + 1)
            const current = sandboxCatalog().find((item) => item.toolId === toolId)
            return { status: 200, value: { ...current, grant: body.grant } }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const staged = stageTools(readBotTools(sandboxCatalog()), sandboxTools, {})
    await assert.rejects(
        saveSandboxEditor(http, {
            botId: ids.bot,
            saved: saved(),
            edits: sandboxEditsFromAction({ desktop: true }, saved()),
            staged,
            options: readSandboxOptions(options()),
            tools: readBotTools(sandboxCatalog()),
        }),
        (error) => {
            assert.equal(error instanceof SandboxGrantError, true)
            assert.equal(error.definitionSaved, true)
            assert.equal(error.retryable, true)
            assert.match(error.message, /sandbox settings were saved/)
            assert.match(error.message, /Retry to finish/)
            assert.equal(ids.write in error.remaining, true)
            assert.equal(error.applied.length > 0, true)
            return true
        },
    )
    assert.equal(puts[0], definitionPath)
    failWrite = false
    const remaining = { [ids.write]: 'allow', [ids.share]: 'allow' }
    const retried = await retrySandboxGrants(http, ids.bot, remaining)
    assert.equal(retried.applied.length, 2)
    assert.equal(puts.filter((path) => path === definitionPath).length, 1)
})

test('registered sandbox actions speak v1 paths and stay inside the chosen space', async () => {
    for (const action of botSandboxActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let current = detail()
    const writes = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: async (url, init) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: scope.account,
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
                    ],
                })
            }
            if (path === defaultsPath) return Response.json(defaults())
            if (path === definitionPath && init.method === 'GET') return Response.json(current)
            if (path === optionsPath) return Response.json(options())
            if (path === toolsPath && init.method === 'GET') return Response.json(sandboxCatalog())
            if (path === statusPath) {
                return Response.json({
                    available: true,
                    hasSandbox: true,
                    state: 'paused',
                    lastUsedAt: '2026-12-18T00:00:00Z',
                    desktop: false,
                    botWorking: false,
                    desktopOffered: true,
                })
            }
            if (path === gitPath) return Response.json([])
            if (path === definitionPath && init.method === 'PUT') {
                writes.push({ path, body: JSON.parse(init.body) })
                current = detail({
                    sandboxSettings: { ...current.sandboxSettings, network: 'allowlist', allowedHosts: ['example.com'] },
                })
                return Response.json(current)
            }
            if (path.startsWith(`${toolsPath}/`) && init.method === 'PUT') {
                writes.push({ path, body: JSON.parse(init.body) })
                const toolId = path.slice(toolsPath.length + 1)
                const found = sandboxCatalog().find((item) => item.toolId === toolId)
                return Response.json({ ...found, grant: JSON.parse(init.body).grant })
            }
            throw new Error(`unexpected ${init.method} ${path}`)
        },
    })
    await request('login', { address: 'https://example.com', email: scope.account, password: 'secret-password' })
    const loaded = await request('sandbox', scope)
    assert.equal(loaded.status.state, 'paused')
    assert.equal(loaded.size, 'custom')
    await assert.rejects(request('sandbox', { ...scope, space: 'outside' }), /another space/)
    const savedNow = await request('saveSandbox', {
        ...scope,
        saved: loaded.definition.saved,
        network: 'allowlist',
        allowedHosts: 'example.com',
        allowSandboxTools: true,
    })
    assert.equal(savedNow.definition.sandboxSettings.network, 'allowlist')
    assert.equal(savedNow.definition.sandboxSettings.size, 'custom')
    assert.equal(writes[0].path, definitionPath)
    assert.equal(writes.length, 6)
})

test('failed grant refresh after save keeps the definition and reports every pending grant', async () => {
    const tools = readBotTools(sandboxCatalog())
    const staged = stageTools(tools, sandboxTools, {})
    const http = client(({ method, path }) => {
        if (path === definitionPath) return { status: 200, value: detail(method === 'PUT' ? { name: 'New name' } : {}) }
        if (path === toolsPath) throw new ApiError(503, 'Refresh failed.')
        throw new Error('Unexpected write')
    })
    await assert.rejects(saveSandboxEditor(http, {
        botId: ids.bot, saved: saved(), edits: { name: 'New name' }, staged, tools, options: readSandboxOptions(options()),
    }), error => {
        assert.ok(error instanceof SandboxGrantError)
        assert.equal(error.definition.name, 'New name')
        assert.deepEqual(error.remaining, staged)
        assert.deepEqual(error.applied, [])
        return true
    })
})

test('a grant changed elsewhere cannot be raised by retrying an older pending grant', async () => {
    const http = client(() => ({ status: 200, value: sandboxCatalog().map(tool =>
        tool.toolId === ids.run ? { ...tool, grant: 'ask' } : tool) }))
    await assert.rejects(retrySandboxGrants(http, ids.bot, { [ids.run]: 'allow' }), /Tool access changed/)
    assert.deepEqual(http.calls.map(call => call.method), ['GET'])
})

test('sandbox draft keeps invalid input dirty and omits inactive or reverted fields', () => {
    const bot = saved()
    const fields = { sandboxPolicy: 'named', sandboxSharedWith: [ids.other], idleTimeoutMinutes: '1.5' }
    assert.match(sandboxDraft(bot, fields, options()).problem, /whole number/)
    const off = sandboxDraft(bot, { ...fields, sandboxPolicy: 'none' }, options())
    assert.equal(off.problem, null)
    assert.deepEqual(off.action, { sandboxPolicy: 'none' })
    const reverted = sandboxDraft(bot, {
        ...fields, sandboxPolicy: 'private', idleTimeoutMinutes: '', network: 'off', allowedHosts: 'bad/path',
    }, options())
    assert.equal(reverted.action, undefined)
    assert.equal(reverted.problem, null)
    const edited = sandboxDraft(bot, { ...fields, idleTimeoutMinutes: '15' }, options())
    assert.deepEqual(edited.action, { ...fields, idleTimeoutMinutes: '15' })
    const previouslyShared = saved({ sandboxPolicy: 'named', sandboxSharedWith: [ids.other] })
    const removed = sandboxDraft(previouslyShared, { sandboxSharedWith: [] }, options())
    assert.deepEqual(removed.action, { sandboxSharedWith: [] })
})

test('sandbox choices intersect server and provider capabilities with each space limit', () => {
    const limits = locks({ sandboxChangeable: false, sandboxPolicy: 'subtree', sandboxNetwork: 'allowlist' })
    assert.deepEqual(sandboxChoices(options(), limits), {
        policies: ['none', 'private', 'subtree'], networks: ['off', 'allowlist'], desktop: false,
    })
    assert.deepEqual(sandboxChoices(options({ networks: ['off', 'open'] }), limits).networks, ['off'])
    assert.deepEqual(sandboxChoices(options({ openNetwork: false })).networks, ['off', 'allowlist'])
    assert.equal(sandboxChoices(options({ desktop: false }), locks({ sandboxDesktop: true })).desktop, false)
    assert.deepEqual(sandboxChoices(options(), locks({ sandboxChangeable: false })).policies, ['none'])
})

test('one profile save combines a screen reader change or reset with sandbox edits and custom sizing', async () => {
    const reader = { modelConnectionId: ids.connection, model: 'star-map' }
    for (const screenReader of [reader, null]) {
        const initial = detail({ sandboxSettings: {
            ...detail().sandboxSettings, desktop: true, screenReader: screenReader ? null : reader,
        } })
        const http = client(({ method, path, body }) => {
            if (path === optionsPath) return { status: 200, value: options() }
            if (path === toolsPath) return { status: 200, value: [] }
            assert.equal(path, definitionPath)
            if (method === 'GET') return { status: 200, value: initial }
            assert.equal(method, 'PUT')
            assert.deepEqual(body.sandboxSettings, {
                ...initial.sandboxSettings, network: 'allowlist', allowedHosts: ['api.sample.test'], screenReader,
            })
            assert.equal(body.sandboxPolicy, 'named')
            assert.deepEqual(body.sandboxSharedWith, [ids.other])
            return { status: 200, value: { ...initial, sandboxSettings: body.sandboxSettings } }
        })
        const bot = readBotDetail(initial)
        const draft = sandboxDraft(bot, {
            sandboxPolicy: 'named', sandboxSharedWith: [ids.other],
            network: 'allowlist', allowedHosts: 'API.Sample.test',
        }, options())
        await handleBotSandbox(http, 'saveSandbox', {
            bot: ids.bot, saved: bot, locks: locks(), screenReader, ...draft.action,
        })
        assert.equal(http.calls.filter((call) => call.method === 'PUT').length, 1)
    }
})

test('the size form honors provider options, whole numbers and deployment ceilings', () => {
    const bot = saved()
    const draft = (fields, limits = {}) => sandboxDraft(bot, fields, options(limits))
    for (const cpu of ['1.5', '-1', 'NaN', '1e2']) assert.match(draft({ cpu }).problem, /whole numbers/)
    for (const cpu of ['', '0']) assert.match(draft({ cpu }).problem, /at least 1 core/)
    assert.match(draft({ memoryMb: '255' }).problem, /at least 256 MB/)
    assert.match(draft({ cpu: '5' }).problem, /at most 4 cores/)
    assert.match(draft({ memoryMb: '4097' }).problem, /4096 MB/)
    assert.match(draft({ cpu: '2' }, { customSize: false }).problem, /cannot set/)
    assert.match(draft({ size: 'large' }).problem, /does not offer/)
    assert.match(draft({ size: 'small' }, { sizes: [] }).problem, /does not offer/)
    const cpuOnly = { sizes: [{ name: 'small', label: 'Small (1 core)', cpu: 1, memoryMb: null }] }
    const change = draft({ cpu: '2' }, cpuOnly)
    assert.equal(change.problem, null)
    assert.equal(sandboxEditsFromAction(change.action, bot).sandboxSettings.memoryMb, null)
    assert.equal(draft({}, cpuOnly).action, undefined)
    assert.equal(draft({ cpu: '3', memoryMb: '3072' }).action, undefined)
    for (const [fields, size, cpu, memoryMb] of [
        [{ cpu: '1', memoryMb: '256' }, 'custom', 1, 256],
        [{ cpu: '2', memoryMb: '' }, 'custom', 2, null],
        [{ size: 'small', cpu: 'wrong' }, 'small', null, null],
        [{ size: '' }, null, null, null],
    ]) {
        const next = draft(fields)
        assert.equal(next.problem, null)
        const changed = sandboxEditsFromAction(next.action, bot).sandboxSettings
        assert.deepEqual([changed.size, changed.cpu, changed.memoryMb], [size, cpu, memoryMb])
    }
})
