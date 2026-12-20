import assert from 'node:assert/strict'
import test from 'node:test'
import { decisionDraft, decisionWrite, fastUseBlock, keepsKey } from '../src/decisionModelForm.ts'

const provider = { kind: 'sample', addressRule: 'account', keyRule: 'required', defaultModel: 'sample-default' }
const saved = {
    kind: provider.kind, model: 'sample-saved', accountId: 'sample-account', address: null,
    hasKey: true, inputPricePerMillion: 0.15, status: 'ready',
}
const key = crypto.randomUUID()

test('edits preserve saved prices including zero and omit the key at the saved destination', () => {
    for (const price of [0.15, 0, null]) {
        const current = { ...saved, inputPricePerMillion: price }
        const draft = decisionDraft(provider, current)
        assert.equal(draft.model, current.model)
        assert.deepEqual(decisionWrite({ ...draft, model: ' other ' }, current, '', false), {
            action: 'setDecisionModel',
            args: { kind: provider.kind, accountId: saved.accountId, address: null, model: 'other', inputPricePerMillion: price },
        })
    }
    const draft = decisionDraft(provider, saved)
    assert.equal(decisionWrite({ ...draft, price: '' }, saved, '', false).args.inputPricePerMillion, null)
    assert.match(decisionWrite({ ...draft, price: 'free' }, saved, key, false).problem, /price/)
})

test('provider and destination changes cannot carry credentials or account fields to another server', () => {
    const changed = { ...decisionDraft(provider, saved), destination: 'new-account' }
    assert.equal(keepsKey(changed, saved), false)
    assert.match(decisionWrite(changed, saved, '', false).problem, /key/)
    const next = decisionDraft({ ...provider, kind: 'other', addressRule: 'address', keyRule: 'optional' }, saved)
    assert.equal(next.model, provider.defaultModel)
    assert.equal(next.destination, '')
    assert.match(decisionWrite(next, saved, '', false).problem, /address/)
    next.destination = 'https://sample.example.test/'
    assert.equal(keepsKey(next, saved), false)
    assert.deepEqual(decisionWrite(next, saved, '', false).args, {
        address: next.destination, accountId: null, kind: 'other', model: provider.defaultModel, inputPricePerMillion: 0.15,
    })
    const fixed = decisionDraft({ ...provider, kind: 'fixed', addressRule: 'fixed' }, saved)
    assert.match(decisionWrite(fixed, saved, '', false).problem, /key/)
    const write = decisionWrite(fixed, saved, key, false)
    assert.equal(write.args.address, null)
    assert.equal(write.args.accountId, null)
    assert.ok(write.args.apiKey === key)
})

test('key replacement writes only the new key and cannot target another provider', () => {
    const draft = decisionDraft(provider, saved)
    const write = decisionWrite(draft, saved, key, true)
    assert.equal(write.action, 'rekeyDecisionModel')
    assert.deepEqual(Object.keys(write.args), ['apiKey'])
    assert.ok(write.args.apiKey === key)
    assert.ok(!JSON.stringify(draft).includes(key))
    assert.ok(!decisionWrite(draft, saved, ' ', true).args)
    assert.ok(!decisionWrite(draft, null, key, true).args)
    assert.ok(!decisionWrite(draft, { ...saved, kind: 'other' }, key, true).args)
})

test('fast computer use needs server permission and a ready model still offered in this space', () => {
    const state = { connection: saved, kinds: [provider], fastComputerUseAllowed: true, judgedRulesAllowed: false }
    assert.equal(fastUseBlock(state), null)
    assert.match(fastUseBlock({ ...state, fastComputerUseAllowed: false }), /server/)
    assert.match(fastUseBlock({ ...state, kinds: [] }), /available/)
    assert.match(fastUseBlock({ ...state, connection: null }), /Connect/)
    for (const status of ['pending', 'failed', 'unknown']) {
        assert.match(fastUseBlock({ ...state, connection: { ...saved, status } }), /test/)
    }
})
