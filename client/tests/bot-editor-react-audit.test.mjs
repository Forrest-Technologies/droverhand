import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { implementedActions } from '../src/actions.ts'

const testsDir = dirname(fileURLToPath(import.meta.url))
const clientDir = resolve(testsDir, '..')
const repoRoot = resolve(clientDir, '..')

const inventory = JSON.parse(readFileSync(resolve(clientDir, 'bot-editor-inventory.json'), 'utf8'))
const auditDoc = readFileSync(resolve(clientDir, 'bot-editor-react-audit.md'), 'utf8')
const openApi = JSON.parse(readFileSync(resolve(repoRoot, 'contracts/openapi/v1.json'), 'utf8'))
const registered = new Set(implementedActions)
const statuses = new Set(['editable', 'partial', 'preserved', 'pilot_only', 'missing'])
const flags = new Set(['yes', 'partial', 'no'])

function loadAudit() {
    const match = auditDoc.match(/```json bot-editor-react-audit\n([\s\S]*?)\n```/)
    assert.ok(match, 'Audit markdown must contain the machine-readable register')
    return JSON.parse(match[1])
}

test('inventory still has 74 unique ids and the original baseline commit', () => {
    assert.equal(inventory.entries.length, 74)
    assert.equal(inventory.baselineCommit, '2d9283c7')
    const ids = inventory.entries.map((entry) => entry.id)
    assert.equal(new Set(ids).size, 74)
})

test('audit covers every inventory id once and totals match the counted statuses', () => {
    const audit = loadAudit()
    assert.equal(audit.date, '2026-12-20')
    assert.equal(audit.issue, 1845)
    assert.equal(audit.auditedCommit, 'e499b2c')
    assert.equal(audit.inventoryBaseline, '2d9283c7')
    assert.equal(audit.deviceVerification, true)
    assert.match(auditDoc, /offline Crew sample in Chromium and on the iPhone Duo simulator/)
    assert.match(auditDoc, /no live account, server or external provider/)
    assert.match(auditDoc, /360 and 1280 px in Daybreak light, Daybreak dark and Night Yard dark/)
    assert.match(auditDoc, /Reconciled 2026-12-20 against Wave 38 develop `e499b2c`/)
    assert.match(auditDoc, /does not credit later waves/)
    for (const id of ['model.reasoning_effort', 'model.web_search', 'model.structured_output', 'model.screen_reader',
        'model.fallbacks_and_chain',
        'look.live_avatar_simli', 'look.live_avatar_talking_avatar', 'voice.speak', 'voice.live', 'bot.lifecycle.remove',
        'sandbox.policy_and_sharing', 'sandbox.network_and_hosts', 'sandbox.idle_timeout_minutes', 'sandbox.desktop',
        'sandbox.staged_tool_grants', 'tools.bulk_group_grants', 'tools.definition_review_confirm', 'rules.space_rule_bot_toggle',
        'rules.bot_rules_crud', 'rules.sentence_and_trial', 'routines.crud_and_run_once', 'routines.call_secret_and_options',
        'memory.enabled', 'memory.compaction', 'memory.compaction_threshold', 'memory.keep_recent_messages',
        'memory.note_character_limits', 'team.build_limits', 'limits.run_limits', 'limits.max_judged_checks',
        'secondary.chat_thread_model_override', 'bot.lifecycle.export', 'secondary.bot_list_import',
        'look.picture_generate', 'secondary.chat_bot_notify', 'secondary.space_voice_and_avatars',
        'secondary.chat_rule_suggestion', 'secondary.space_routines', 'secondary.bot_initiative_and_plan',
        'secondary.git_bot_access', 'secondary.space_rules', 'secondary.space_bot_defaults']) {
        assert.equal(audit.entries.find(entry => entry.id === id)?.status, 'editable', id)
    }
    assert.equal(audit.entries.find(entry => entry.id === 'secondary.bot_sandbox_console')?.status, 'partial')
    assert.equal(audit.entries.find(entry => entry.id === 'secondary.bot_sandbox_console')?.screen, 'partial')
    assert.match(auditDoc, /Waiting runs can take over a snapshot, send input and answer a secret card/)
    assert.match(auditDoc, /standalone sandbox console/)

    const inventoryIds = inventory.entries.map((entry) => entry.id)
    const auditIds = audit.entries.map((entry) => entry.id)
    assert.deepEqual(auditIds, inventoryIds, 'Audit register must list every inventory id in inventory order')
    assert.equal(new Set(auditIds).size, 74)

    const counted = {
        entries: audit.entries.length,
        editable: 0,
        partial: 0,
        preserved: 0,
        pilot_only: 0,
        missing: 0,
        serverPresent: 0,
        screenPresent: 0,
        tsComplete: 0,
        liveReachable: 0,
    }

    for (const entry of audit.entries) {
        assert.ok(statuses.has(entry.status), `Unknown status on ${entry.id}: ${entry.status}`)
        assert.ok(flags.has(entry.screen), `Unknown screen flag on ${entry.id}`)
        assert.ok(flags.has(entry.ts), `Unknown ts flag on ${entry.id}`)
        assert.equal(entry.server, 'yes', `${entry.id} must record the current server as present`)
        assert.ok(entry.live === 'yes' || entry.live === 'no', `Unknown live flag on ${entry.id}`)
        counted[entry.status] += 1
        if (entry.server === 'yes') counted.serverPresent += 1
        if (entry.screen === 'yes' || entry.screen === 'partial') counted.screenPresent += 1
        if (entry.ts === 'yes') counted.tsComplete += 1
        if (entry.live === 'yes') counted.liveReachable += 1

        const registeredActions = entry.actions.filter((action) => registered.has(action))
        if (entry.status === 'editable') {
            assert.equal(entry.live, 'yes', `${entry.id} is editable, so it must be live-reachable`)
            assert.equal(entry.ts, 'yes', `${entry.id} is editable, so required TypeScript actions must be registered`)
            assert.ok(entry.actions.length > 0, `${entry.id} needs the actions its screen calls`)
            assert.deepEqual(
                registeredActions,
                entry.actions,
                `${entry.id} lists an action that createApiTransport does not register`,
            )
        }
        if (entry.status === 'pilot_only') {
            assert.notEqual(entry.screen, 'no', `${entry.id} is pilot-only, so a screen must exist`)
            assert.equal(entry.live, 'no', `${entry.id} is pilot-only, so it is not live-reachable`)
            assert.ok(
                entry.actions.some((action) => !registered.has(action)),
                `${entry.id} is pilot-only, so at least one screen action must be unregistered`,
            )
        }
        if (entry.status === 'partial') {
            assert.notEqual(entry.screen, 'no', `${entry.id} is partial, so a screen must exist`)
            assert.equal(entry.live, 'no', `${entry.id} is partial, so the full job is not live-reachable`)
            assert.equal(entry.ts, 'yes', `${entry.id} is partial, so the actions its screen calls must be registered`)
            assert.ok(entry.actions.length > 0, `${entry.id} needs the actions its screen calls`)
            assert.deepEqual(
                registeredActions,
                entry.actions,
                `${entry.id} lists an action that createApiTransport does not register`,
            )
        }
        if (entry.status === 'preserved') {
            assert.equal(entry.live, 'no', `${entry.id} is preserved, not an editable live-host job`)
            assert.equal(entry.ts, 'yes', `${entry.id} is preserved, so the TypeScript definition path must keep it`)
        }
        if (entry.live === 'yes') {
            assert.equal(entry.status, 'editable', `${entry.id} is live-reachable only when it is editable`)
        }

        assert.match(auditDoc, new RegExp(`\\| \`${entry.id}\` \\| ${entry.status} \\|`))
    }

    assert.deepEqual(counted, audit.totals)
    assert.equal(
        counted.editable + counted.partial + counted.preserved + counted.pilot_only + counted.missing,
        74,
    )
    assert.match(auditDoc, /\| `editable` \| 66 \|/)
    assert.match(auditDoc, /\| `partial` \| 1 \|/)
    assert.match(auditDoc, /\| `preserved` \| 3 \|/)
    assert.match(auditDoc, /\| `pilot_only` \| 0 \|/)
    assert.match(auditDoc, /\| `missing` \| 4 \|/)
    assert.match(auditDoc, /\| \*\*Total\*\* \| \*\*74\*\* \|/)
})

test('every inventory OpenAPI operation is still present on the current server contract', () => {
    for (const entry of inventory.entries) {
        for (const op of entry.openApiOperations) {
            const pathItem = openApi.paths[op.path]
            assert.ok(pathItem, `${entry.id} references missing path ${op.path}`)
            const methodDef = pathItem[op.method.toLowerCase()]
            assert.ok(methodDef, `${entry.id} references missing ${op.method} ${op.path}`)
            assert.equal(methodDef.operationId, op.operationId)
        }
    }
})
