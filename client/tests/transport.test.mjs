import test from 'node:test'
import assert from 'node:assert/strict'
import { call, configureTransport } from '../src/client.ts'

test('only the host binds transport and receives the scoped call and event callback', async () => {
    await assert.rejects(call('resume'), /Missing client transport/)
    const scope = { account: 'sample', space: 'sample-space' }
    const events = []
    configureTransport(async (action, args, receive) => {
        assert.equal(action, 'subscribe')
        assert.deepEqual(args, scope)
        receive({ kind: 'updated' })
        return 42
    })
    assert.throws(() => configureTransport(async () => {}), /already configured/)
    assert.equal(await call('subscribe', scope, event => events.push(event)), 42)
    assert.deepEqual(events, [{ kind: 'updated' }])
})
