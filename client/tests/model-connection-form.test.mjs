import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { connectionWrite, keyProviders, removalProblem, testConnection } from '../src/modelConnectionForm.ts'

const fixed = { kind: 'hosted', keyRule: 'required', addressRule: 'fixed' }
const custom = { kind: 'compatible', keyRule: 'optional', addressRule: 'required' }
const draft = {
    provider: fixed,
    name: ' Sample lab ',
    baseUrl: ' https://sample.invalid/v1 ',
    defaultModel: ' sample/summary ',
    apiKey: '',
}
const saved = { id: randomUUID(), name: 'Sample lab', kind: fixed.kind, status: 'pending', hasKey: true }

test('provider choices respect the supplied order and exclude sign-in kinds', () => {
    assert.deepEqual(keyProviders([]), [])
    assert.deepEqual(keyProviders([custom, { kind: 'plan_signin' }, fixed]), [custom, fixed])
})

test('a fixed provider requires a name and key and never receives a leftover address', () => {
    const apiKey = randomUUID()
    assert.match(connectionWrite({ ...draft, name: ' ', apiKey }).problem, /name/)
    assert.match(connectionWrite({ ...draft, apiKey: ' ' }).problem, /API key/)
    assert.deepEqual(connectionWrite({ ...draft, apiKey }), {
        action: 'createModelConnection',
        args: { name: saved.name, kind: fixed.kind, defaultModel: 'sample/summary', apiKey },
    })
})

test('a custom provider needs a plain server address and omits blank optional fields', () => {
    const fields = { ...draft, provider: custom, defaultModel: ' ' }
    assert.deepEqual(connectionWrite(fields), {
        action: 'createModelConnection',
        args: { name: saved.name, kind: custom.kind, baseUrl: draft.baseUrl.trim() },
    })
    for (const baseUrl of ['', 'sample.invalid', 'file:///sample', 'https://user@sample.invalid',
        'https://sample.invalid/?query', 'https://sample.invalid/#fragment']) {
        const result = connectionWrite({ ...fields, baseUrl })
        assert.match(result.problem, /address/)
        assert.equal(result.args, undefined)
    }
})

test('a key change sends only the selected id and a nonblank replacement', () => {
    const apiKey = randomUUID()
    assert.match(connectionWrite({ connection: saved, apiKey: ' ' }).problem, /key/)
    assert.deepEqual(connectionWrite({ connection: saved, apiKey }), {
        action: 'rekeyModelConnection',
        args: { connection: saved.id, apiKey },
    })
})

test('a resolved provider refusal overrides even a previously ready status', async () => {
    const reply = {
        succeeded: false,
        message: 'Try again later.',
        failure: 'rate_limited',
        connection: { ...saved, status: 'ready' },
    }
    const result = await testConnection(async () => reply, saved)
    assert.deepEqual(result, reply)
})

test('a rejected test keeps the saved row without retrying a test or write or exposing the error', async () => {
    const calls = []
    const sensitive = randomUUID()
    const result = await testConnection(async (action, args) => {
        calls.push({ action, args })
        throw new Error(sensitive)
    }, saved)
    assert.deepEqual(calls, [{ action: 'testModelConnection', args: { connection: saved.id } }])
    assert.equal(result.succeeded, false)
    assert.equal(result.connection, saved)
    assert.equal(result.message.includes(sensitive), false)
    assert.match(result.message, /test again/)
})

test('removal conflicts explain dependencies while uncertain writes call for a reload', () => {
    assert.match(removalProblem({ status: 409 }), /in use.*bots.*space defaults/)
    assert.match(removalProblem(new Error()), /Reload/)
})
