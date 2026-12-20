import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { changedDefaults, defaultsForm, editedFields, effectiveForm } from '../src/botDefaultsForm.ts'
import { editsOf, mergeBotDefaults, StaleBotDefaults } from '../src/botDefaults.ts'

const connectionId = randomUUID()
const saved = {
    modelConnectionId: connectionId, model: 'sample', voice: null,
    memoryEnabled: true, memoryChangeable: true,
    sandboxPolicy: 'private', sandboxNetwork: 'open', sandboxDesktop: true, sandboxChangeable: true,
    maxSteps: 10, maxTokens: null, maxDelegations: 0, limitsChangeable: true,
}
const form = defaultsForm(saved)

test('unchanged and reverted fields stay out of the save, including zero and inherited limits', () => {
    assert.deepEqual(changedDefaults(saved, form), {})
    assert.deepEqual(changedDefaults(saved, {
        ...form, model: ' sample ', maxSteps: '010', maxTokens: ' ', maxDelegations: '0',
    }), {})
    assert.deepEqual(changedDefaults(saved, { ...form, maxSteps: '', maxTokens: '500' }),
        { maxSteps: '', maxTokens: '500' })
    assert.throws(() => editsOf(changedDefaults(saved, { ...form, maxSteps: '1.0' })), /model calls/)
})

test('disabling a sandbox previews both lost capabilities and preserves choices if undone', () => {
    const off = { ...form, sandboxPolicy: 'none' }
    assert.equal(effectiveForm(off).sandboxNetwork, 'off')
    assert.equal(effectiveForm(off).sandboxDesktop, false)
    assert.deepEqual(changedDefaults(saved, off), {
        sandboxPolicy: 'none', sandboxNetwork: 'off', sandboxDesktop: false,
    })
    assert.deepEqual(changedDefaults(saved, { ...off, sandboxPolicy: 'private' }), {})
})

test('review and save target only edited slots and locks, even after another admin updates defaults', () => {
    const speak = { connectionId, model: 'sample read', voice: null }
    const live = { connectionId, model: 'sample talk', voice: 'sample' }
    const edits = changedDefaults(saved, { ...form, memoryChangeable: false, voice: { speak, live: null } })
    assert.deepEqual(edits, { memoryChangeable: false, voice: { speak } })
    assert.deepEqual(editedFields(edits), ['memoryChangeable', 'voice.speak'])
    const current = { ...saved, voice: { speak: null, live }, maxTokens: 100 }
    const state = { defaults: current, openNetworkAllowed: true, desktopAllowed: true }
    assert.deepEqual(mergeBotDefaults(state, saved, edits), { ...current, memoryChangeable: false, voice: { speak, live } })
    current.voice.speak = { ...speak, voice: 'another' }
    assert.throws(() => mergeBotDefaults(state, saved, edits), StaleBotDefaults)
    assert.deepEqual(changedDefaults(current, { ...defaultsForm(current), voice: { speak: null, live } }),
        { voice: { speak: null } })
})

test('clearing the model explicitly clears the connection and leaves unrelated fields alone', () => {
    const cleared = { modelConnectionId: null, model: null }
    assert.deepEqual(changedDefaults(saved, { ...form, ...cleared }), cleared)
})
