import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { changedGrants, grantDraft } from '../src/gitAccessDraft.ts'
import { extensionFields } from '../src/extensionForm.ts'
import { slotChoice } from '../src/voiceSettings.ts'
import { cellularVoiceBodyOf } from '../src/phoneConnections.ts'

const botId = randomUUID()
const existing = { botId: randomUUID(), access: 'read', repositories: ['sample'] }
const account = { usesPersonalAccess: false, bots: [{ ...existing, botName: 'Sample' }] }

test('Git grants preserve other bots and require an explicit all-repositories choice', () => {
    const draft = grantDraft(account, botId)
    assert.equal(draft.all, false)
    assert.equal(changedGrants(account, draft), null)
    draft.access = 'read'
    assert.equal(changedGrants(account, draft), null)
    draft.repositories = ['  ']
    assert.equal(changedGrants(account, draft), null)
    draft.repositories = ['sample']
    assert.deepEqual(changedGrants(account, draft), [existing, { botId, access: 'read', repositories: ['sample'] }])
    draft.all = true
    assert.deepEqual(changedGrants(account, draft), [existing, { botId, access: 'read', repositories: [] }])
})

test('Git revocation removes exactly one grant and unchanged drafts do not save', () => {
    const draft = grantDraft(account, existing.botId)
    assert.equal(changedGrants(account, draft), null)
    assert.deepEqual(changedGrants(account, { ...draft, access: 'off' }), [])
    assert.deepEqual(account.bots[0].repositories, ['sample'])
})

test('token grants expose only off and full token access', () => {
    const token = { usesPersonalAccess: true, bots: [] }
    const draft = grantDraft(token, botId)
    assert.equal(changedGrants(token, draft), null)
    assert.equal(changedGrants(token, { ...draft, access: 'read' }), null)
    assert.deepEqual(changedGrants(token, { ...draft, access: 'write' }), [{ botId, access: 'write', repositories: [] }])
})

test('extension forms retain only declared non-secret settings across retries', () => {
    const item = {
        parts: { settings: [
            { key: 'key', type: 'secret' }, { key: 'region', type: 'choice', default: 'eu' },
            { key: 'notify', type: 'toggle' },
        ] },
        filledSettings: { key: randomUUID(), extra: randomUUID() },
    }
    assert.deepEqual(extensionFields(item), { key: '', region: 'eu', notify: 'false' })
    assert.deepEqual(extensionFields(item, { key: randomUUID(), region: 'us', notify: 'true' }),
        { key: '', region: 'us', notify: 'true' })
})

test('cellular choice uses the saved voice and resets automatic or server sources to null', () => {
    const choice = { connectionId: randomUUID(), model: 'sample-live', voice: 'sample' }
    const selected = { ...choice, automatic: false, isServer: false }
    assert.deepEqual(cellularVoiceBodyOf({ choice: slotChoice({ selected }) }), { choice })
    assert.equal(slotChoice({ selected: { ...selected, automatic: true } }), null)
    assert.equal(slotChoice({ selected: { ...selected, isServer: true } }), null)
})
