import assert from 'node:assert/strict'
import test from 'node:test'
import { checkAddress } from '../src/checkAddress.ts'

test('Connect asks for an address before making a request', async () => {
    await assert.rejects(checkAddress(assert.fail, '  '), /Enter the address of your DroverHand server/)
})

test('Connect only probes the address and returns the transport’s chosen origin', async () => {
    const address = ' sample.example.test/sign-in '
    const origin = 'https://sample.example.test'
    const calls = []
    const checked = await checkAddress(async (...args) => {
        calls.push(args)
        return { address: origin }
    }, address)
    assert.deepEqual(calls, [['checkServer', { address }]])
    assert.equal(checked, origin)
})

test('a failed or missing acknowledgement cannot promote the typed address', async () => {
    const problem = new Error('Check the network and try again.')
    const address = 'https://sample.example.test'
    await assert.rejects(checkAddress(async () => { throw problem }, address), error => error === problem)
    for (const response of [null, {}, { address: '' }]) {
        await assert.rejects(checkAddress(async () => response, address), /Check the address and try again/)
    }
})
