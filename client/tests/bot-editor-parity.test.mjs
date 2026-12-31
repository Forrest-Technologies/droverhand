import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import {
    botModelChange,
    botPreferences,
    crewTree,
    editHandle,
    managers,
    modelLimits,
    patch,
    portraitEdit,
} from '../src/crewTree.ts'
import { botLevels, editable, initial } from '../src/approvals.ts'

const testsDir = dirname(fileURLToPath(import.meta.url))
const clientDir = resolve(testsDir, '..')
const repoRoot = resolve(clientDir, '..')

const inventory = JSON.parse(readFileSync(resolve(clientDir, 'bot-editor-inventory.json'), 'utf8'))
const parityDoc = readFileSync(resolve(clientDir, 'bot-editor-parity.md'), 'utf8')
const gatewayDoc = readFileSync(resolve(clientDir, 'gateway-inventory.md'), 'utf8')
const openApi = JSON.parse(readFileSync(resolve(repoRoot, 'contracts/openapi/v1.json'), 'utf8'))

function loadManagedApiMethods() {
    const dir = resolve(repoRoot, 'src/Drover.Client')
    if (!existsSync(dir)) return null
    const methods = new Set()
    for (const file of readdirSync(dir)) {
        if (!file.startsWith('DroverApi') || !file.endsWith('.cs')) continue
        const source = readFileSync(resolve(dir, file), 'utf8')
        const pattern = /public\s+(?:async\s+)?[\w<>?,.[\] ]+?\s+([A-Z]\w*)\s*\(/g
        for (const match of source.matchAll(pattern)) {
            methods.add(match[1])
        }
    }
    return methods
}

function loadGatewayActions() {
    const actions = new Set()
    for (const match of gatewayDoc.matchAll(/^\|\s*`([^`]+)`\s*\|/gm)) {
        actions.add(match[1])
    }
    return actions
}

test('inventory slices form an acyclic prioritized sequence and every entry maps to a valid slice', () => {
    assert.ok(inventory.slices.length >= 5, 'Expected multiple prioritized implementation slices')
    const sliceIds = new Set(inventory.slices.map((slice) => slice.id))
    assert.equal(sliceIds.size, inventory.slices.length, 'Slice IDs must be unique')

    const priorities = inventory.slices.map((slice) => slice.priority)
    assert.deepEqual(
        priorities,
        [...priorities].sort((a, b) => a - b),
        'Slices must be ordered by priority',
    )

    const sliceById = new Map(inventory.slices.map((slice) => [slice.id, slice]))
    for (const slice of inventory.slices) {
        for (const dep of slice.dependsOn) {
            assert.ok(sliceById.has(dep), `Slice ${slice.id} depends on unknown slice ${dep}`)
            assert.ok(
                sliceById.get(dep).priority < slice.priority,
                `Slice ${slice.id} must have a higher priority number than dependency ${dep}`,
            )
        }
    }

    const validCategories = new Set(['primary_field', 'primary_action', 'secondary_path', 'api_only_field'])
    const validSaveModes = new Set([
        'definition_draft',
        'staged_with_definition',
        'immediate',
        'secondary_screen',
        'read_only',
        'retired',
    ])
    const validPilotStatuses = new Set(['full', 'partial', 'read_only', 'missing', 'retired'])
    const seenIds = new Set()
    const entriesPerSlice = new Map()

    for (const entry of inventory.entries) {
        assert.ok(!seenIds.has(entry.id), `Duplicate inventory entry id: ${entry.id}`)
        seenIds.add(entry.id)
        assert.ok(validCategories.has(entry.category), `Invalid category on ${entry.id}: ${entry.category}`)
        assert.ok(validSaveModes.has(entry.saveMode), `Invalid saveMode on ${entry.id}: ${entry.saveMode}`)
        assert.ok(
            validPilotStatuses.has(entry.pilotCoverage.status),
            `Invalid pilotCoverage.status on ${entry.id}: ${entry.pilotCoverage.status}`,
        )
        assert.ok(sliceIds.has(entry.slice), `Entry ${entry.id} references unknown slice ${entry.slice}`)
        assert.ok(entry.authorization?.readRole && entry.authorization?.writeRole, `Missing auth on ${entry.id}`)
        assert.ok(entry.inheritance?.scope && entry.inheritance?.effectiveValueRule, `Missing inheritance on ${entry.id}`)
        assert.ok(entry.validation?.length > 0, `Missing validation note on ${entry.id}`)
        entriesPerSlice.set(entry.slice, (entriesPerSlice.get(entry.slice) ?? 0) + 1)
    }

    for (const slice of inventory.slices) {
        assert.ok((entriesPerSlice.get(slice.id) ?? 0) > 0, `Slice ${slice.id} has no assigned entries`)
    }
})

test('every OpenAPI operation and schema property in the inventory exists in contracts/openapi/v1.json', () => {
    for (const entry of inventory.entries) {
        for (const op of entry.openApiOperations) {
            const pathItem = openApi.paths[op.path]
            assert.ok(pathItem, `Entry ${entry.id} references missing OpenAPI path: ${op.path}`)
            const methodDef = pathItem[op.method.toLowerCase()]
            assert.ok(
                methodDef,
                `Entry ${entry.id} references missing method ${op.method} on ${op.path}`,
            )
            assert.equal(
                methodDef.operationId,
                op.operationId,
                `Entry ${entry.id} operationId mismatch on ${op.method} ${op.path}`,
            )
        }

        for (const ref of entry.openApiSchemaProps) {
            const schema = openApi.components.schemas[ref.schema]
            assert.ok(schema, `Entry ${entry.id} references missing OpenAPI schema: ${ref.schema}`)
            assert.ok(
                Object.prototype.hasOwnProperty.call(schema.properties ?? {}, ref.property),
                `Entry ${entry.id} references missing property ${ref.schema}.${ref.property}`,
            )
        }
    }
})

test('every property of BotDetail, UpdateBotRequest, CreateBotRequest, nested bodies, and BotDefaultsBody is inventoried', () => {
    const mapped = new Set()
    for (const entry of inventory.entries) {
        for (const ref of entry.openApiSchemaProps) {
            mapped.add(`${ref.schema}.${ref.property}`)
        }
    }

    const auditedSchemas = [
        'BotDetail',
        'UpdateBotRequest',
        'CreateBotRequest',
        'BotAvatarBody',
        'ModelSettingsBody',
        'MemorySettingsBody',
        'SandboxSettingsBody',
        'ScreenReaderBody',
        'BuildLimitsBody',
        'RunLimitsBody',
        'BotVoiceBody',
        'VoiceChoiceBody',
        'BotDefaultsBody',
    ]

    const missing = []
    for (const schemaName of auditedSchemas) {
        const props = Object.keys(openApi.components.schemas[schemaName]?.properties ?? {})
        for (const prop of props) {
            const key = `${schemaName}.${prop}`
            if (!mapped.has(key)) missing.push(key)
        }
    }

    assert.deepEqual(
        missing,
        [],
        `Uninventoried OpenAPI bot schema properties: ${missing.join(', ')}`,
    )
})

test('every bot-configuration endpoint in contracts/openapi/v1.json is covered by the inventory', () => {
    const mappedOps = new Set()
    for (const entry of inventory.entries) {
        for (const op of entry.openApiOperations) {
            mappedOps.add(`${op.method.toUpperCase()} ${op.path}`)
        }
    }

    // Pinning belongs to personal Chats navigation in the shared client.
    const register = JSON.parse(readFileSync(resolve(repoRoot, 'docs/migration/inventory.json'), 'utf8'))
    const inbox = register.capabilities.find(item => item.id === 'chat.inbox-search')
    const pin = '/api/spaces/{spaceId}/bots/{botId}/pin'
    assert.ok(inbox.operations.includes(openApi.paths[pin].put.operationId))
    assert.ok(inbox.actions.includes('setBotPin'))
    mappedOps.add('PUT ' + pin)

    // Conversation, file-exchange, and usage routes under /bots/{botId} are outside bot settings.
    const nonSettingsBotPaths = new Set([
        // What a bot proposes overnight and the pages it keeps are content. The register has them as bots.initiative and bots.knowledge.
        '/api/spaces/{spaceId}/bots/{botId}/dreams',
        '/api/spaces/{spaceId}/bots/{botId}/files',
        '/api/spaces/{spaceId}/bots/{botId}/knowledge',
        '/api/spaces/{spaceId}/bots/{botId}/main-thread',
        // Whose chats a person keeps apart is theirs, not the bot's. The register has it under bots.memory-notes.
        '/api/spaces/{spaceId}/bots/{botId}/memory/private',
        '/api/spaces/{spaceId}/bots/{botId}/side-chats',
        // Skills arrived after this dated audit. The migration register records them as bots.skills.
        '/api/spaces/{spaceId}/bots/{botId}/skills',
        '/api/spaces/{spaceId}/bots/{botId}/skills/{skillId}',
        '/api/spaces/{spaceId}/bots/{botId}/threads',
    ])

    const trackedPrefixes = [
        '/api/spaces/{spaceId}/bots',
        '/api/spaces/{spaceId}/bot-defaults',
        '/api/spaces/{spaceId}/approvals',
        '/api/spaces/{spaceId}/instructions',
        '/api/spaces/{spaceId}/rules',
        '/api/spaces/{spaceId}/model-fallbacks',
        '/api/spaces/{spaceId}/sandbox-secrets',
        '/api/spaces/{spaceId}/schedules',
        '/api/spaces/{spaceId}/voice/simli',
        '/api/spaces/{spaceId}/voice/talking-avatar',
    ]

    const unmapped = []
    for (const [path, pathItem] of Object.entries(openApi.paths)) {
        if (nonSettingsBotPaths.has(path)) continue
        if (!trackedPrefixes.some((prefix) => path === prefix || path.startsWith(prefix + '/'))) continue
        for (const method of ['get', 'post', 'put', 'delete', 'patch']) {
            if (!pathItem[method]) continue
            const key = `${method.toUpperCase()} ${path}`
            if (!mappedOps.has(key)) unmapped.push(`${key} (${pathItem[method].operationId})`)
        }
    }

    assert.deepEqual(
        unmapped,
        [],
        `Uninventoried OpenAPI bot/settings endpoints: ${unmapped.join(', ')}`,
    )
})

test('every cited source file, managed client method, pilot gateway action, and markdown entry exists', () => {
    const managedMethods = loadManagedApiMethods()
    const gatewayActions = loadGatewayActions()

    for (const entry of inventory.entries) {
        const files = managedMethods
            ? [...entry.nativeSources, ...entry.serverSources, ...entry.pilotCoverage.sources]
            : [...entry.pilotCoverage.sources]
        for (const file of files) {
            assert.ok(
                existsSync(resolve(repoRoot, file)),
                `Entry ${entry.id} cites missing file: ${file}`,
            )
        }

        if (managedMethods) {
            for (const method of entry.managedApiMethods) {
                assert.ok(
                    managedMethods.has(method),
                    `Entry ${entry.id} cites missing Drover.Client method: ${method}`,
                )
            }
        }

        for (const action of entry.pilotCoverage.gatewayActions) {
            assert.ok(
                gatewayActions.has(action),
                `Entry ${entry.id} cites unknown pilot gateway action: ${action}`,
            )
        }

        assert.ok(
            parityDoc.includes(`\`${entry.id}\``),
            `Entry ${entry.id} is missing from client/bot-editor-parity.md`,
        )
    }
})

test('handle validation matches BotService rules (1..100 lowercase alnum/hyphens, bounded ends)', () => {
    assert.deepEqual(editHandle('helper', 'helper'), { invalid: false, patch: {} })
    assert.deepEqual(editHandle('helper', '  helper  '), { invalid: false, patch: {} })
    assert.deepEqual(editHandle('helper', 'a'), { invalid: false, patch: { handle: 'a' } })
    assert.deepEqual(editHandle('helper', 'bot-1-alpha'), {
        invalid: false,
        patch: { handle: 'bot-1-alpha' },
    })
    assert.equal(editHandle('helper', 'a'.repeat(100)).invalid, false)
    assert.equal(editHandle('helper', 'a'.repeat(101)).invalid, true)

    for (const bad of ['', ' ', '-lead', 'trail-', 'Upper', 'under_score', 'has space', 'dot.name']) {
        assert.equal(editHandle('helper', bad).invalid, true, `Expected handle "${bad}" to be invalid`)
    }
})

test('model temperature and maxOutputTokens validation matches BotService ranges and preserves unedited fields', () => {
    const original = { temperature: 0.7, maxOutputTokens: 4096 }

    assert.deepEqual(modelLimits(original, {}), { problem: '', patch: {} })
    assert.deepEqual(modelLimits(original, { temperature: '0' }), {
        problem: '',
        patch: {
            limits: { temperature: 0 },
            previousLimits: { temperature: 0.7 },
        },
    })
    assert.deepEqual(modelLimits(original, { temperature: '1,25' }), {
        problem: '',
        patch: {
            limits: { temperature: 1.25 },
            previousLimits: { temperature: 0.7 },
        },
    })
    assert.deepEqual(modelLimits(original, { temperature: '' }), {
        problem: '',
        patch: {
            limits: { temperature: null },
            previousLimits: { temperature: 0.7 },
        },
    })
    assert.match(modelLimits(original, { temperature: '2.1' }).problem, /0 to 2/)
    assert.match(modelLimits(original, { temperature: '-0.1' }).problem, /0 to 2/)

    assert.deepEqual(modelLimits(original, { maxOutputTokens: '1000000' }), {
        problem: '',
        patch: {
            limits: { maxOutputTokens: 1_000_000 },
            previousLimits: { maxOutputTokens: 4096 },
        },
    })
    assert.match(modelLimits(original, { maxOutputTokens: '0' }).problem, /1 to 1,000,000/)
    assert.match(modelLimits(original, { maxOutputTokens: '1000001' }).problem, /1 to 1,000,000/)
    assert.match(modelLimits(original, { maxOutputTokens: '12.5' }).problem, /1 to 1,000,000/)
})

test('partial bot definition edits isolate fields and protect live avatars and retired sprite sheets', () => {
    const base = {
        id: 'b1',
        handle: 'bot-one',
        handleChosen: false,
        followsName: true,
        modelConnectionId: 'conn-1',
        model: 'gpt-sample',
        name: 'Bot One',
        descriptionForBots: 'Helps with triage',
        instructions: 'Be concise.',
        approvalLevel: 'space',
        status: 'active',
        sandboxPolicy: 'none',
        memoryEnabled: false,
        acceptsBotRequests: true,
        initiativeAllowed: true,
        ignoresSpaceInstructions: false,
        suggestRules: true,
    }

    assert.deepEqual(patch(base, 'Bot One', 'Helps with triage', 'Be concise.', 'space'), {})
    assert.deepEqual(patch(base, 'Bot One', '', 'Be concise.', 'risky'), {
        description: '',
        approval: 'risky',
    })
    assert.deepEqual(botModelChange(base, 'conn-1', ' gpt-sample '), {})
    assert.deepEqual(botModelChange(base, 'conn-2', 'claude-sample'), {
        connection: 'conn-2',
        model: 'claude-sample',
    })

    assert.deepEqual(portraitEdit({ liveFace: true, fileId: 'f1' }, 'file:///new.png', ''), {
        portrait: 'file:///new.png', previousFile: 'f1',
    })
    assert.deepEqual(portraitEdit({ liveFace: true, fileId: 'f1' }, null, '🦊'), {
        symbol: '🦊', previousFile: 'f1',
    })
    assert.deepEqual(portraitEdit({ sheetFileId: 's1', fileId: 'f1' }, null, '🦊'), {})
    assert.deepEqual(portraitEdit({ fileId: 'f1' }, undefined, '🦊'), {})
    assert.deepEqual(portraitEdit({ fileId: 'f1' }, null, '🦊'), {
        symbol: '🦊',
        previousFile: 'f1',
    })
    assert.deepEqual(botPreferences({ ...base, fileId: 'f1' }, { memoryEnabled: true }, '🦊'), {
        memoryEnabled: true,
    })
})

test('approval narrowing enforces server floor, space lock, and admin-only editing', () => {
    const policy = {
        level: 'never',
        inForce: 'risky',
        locked: true,
        levels: [
            { value: 'writes', title: 'Ask before writes', detail: '', allowed: true },
            { value: 'risky', title: 'Ask before risky', detail: '', allowed: true },
            { value: 'never', title: 'Never ask', detail: '', allowed: false },
        ],
        job: '',
        lockLabel: '',
        lockAbout: '',
        unchanged: '',
        memberNote: '',
    }

    assert.deepEqual(
        botLevels(policy).map((level) => level.value),
        ['writes', 'risky'],
    )
    assert.deepEqual(initial(policy), { level: 'risky', locked: true })
    assert.equal(editable(policy, { level: 'writes', locked: true }, false), false)
    assert.equal(editable(policy, { level: 'writes', locked: true }, true), true)
    assert.equal(editable(policy, { level: 'never', locked: true }, true), false)
})

test('crew hierarchy prevents self-parenting and descendant cycles without dropping bots', () => {
    const bots = [
        { id: 'root', name: 'Root', handle: 'root', model: 'm', status: 'active' },
        { id: 'lead', name: 'Lead', handle: 'lead', model: 'm', status: 'active', parentBotId: 'root' },
        { id: 'worker', name: 'Worker', handle: 'worker', model: 'm', status: 'active', parentBotId: 'lead' },
        { id: 'peer', name: 'Peer', handle: 'peer', model: 'm', status: 'active' },
    ]

    assert.deepEqual(
        managers(bots, 'lead').map((b) => b.id),
        ['root', 'peer'],
    )
    assert.deepEqual(
        crewTree(bots).map(({ bot, depth }) => [bot.id, depth]),
        [
            ['root', 0],
            ['lead', 1],
            ['worker', 2],
            ['peer', 0],
        ],
    )
})

test('inventory tracks current React pilot coverage gaps explicitly for #1845 planning', () => {
    const byStatus = new Map()
    for (const entry of inventory.entries) {
        const list = byStatus.get(entry.pilotCoverage.status) ?? []
        list.push(entry.id)
        byStatus.set(entry.pilotCoverage.status, list)
    }

    // Core gaps that must remain tracked until their slices ship.
    const missing = new Set(byStatus.get('missing') ?? [])
    for (const requiredGap of [
        'bot.lifecycle.remove',
        'model.reasoning_effort',
        'model.web_search',
        'model.structured_output',
        'model.screen_reader',
        'model.fallbacks_and_chain',
        'look.picture_generate',
        'look.live_avatar_simli',
        'look.live_avatar_talking_avatar',
        'voice.speak',
        'voice.live',
        'tools.bulk_group_grants',
        'rules.bot_rules_crud',
        'memory.compaction',
        'memory.compaction_threshold',
        'routines.crud_and_run_once',
        'sandbox.network_and_hosts',
        'sandbox.desktop',
        'sandbox.staged_tool_grants',
        'team.build_limits',
        'limits.run_limits',
        'secondary.space_bot_defaults',
    ]) {
        assert.ok(missing.has(requiredGap), `Expected ${requiredGap} to be tracked as missing in pilot`)
    }

    assert.ok(
        (byStatus.get('retired') ?? []).includes('look.retired_sprite_animation'),
        'Retired sprite animation must remain marked retired',
    )
})
