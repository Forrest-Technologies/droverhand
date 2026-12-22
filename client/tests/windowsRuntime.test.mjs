import test from 'node:test'
import assert from 'node:assert/strict'
import { installAbort, Utf8Decoder } from '../src/windowsRuntime.ts'

const host = {}
installAbort(host)

test('an abort keeps its reason and calls each listener once', () => {
    const controller = new host.AbortController()
    const seen = []
    const removed = () => seen.push('removed')
    controller.signal.addEventListener('abort', () => seen.push('once'), { once: true })
    controller.signal.addEventListener('abort', { handleEvent: (event) => seen.push(event.target.reason) })
    controller.signal.addEventListener('abort', removed)
    controller.signal.removeEventListener('abort', removed)
    controller.abort('left')
    controller.abort('again')
    assert.deepEqual(seen, ['once', 'left'])
    assert.equal(controller.signal.reason, 'left')
    assert.throws(() => controller.signal.throwIfAborted(), (error) => error === 'left')
})

test('an abort without a reason and a timeout carry the standard error names', async () => {
    const controller = new host.AbortController()
    controller.abort()
    assert.equal(controller.signal.reason.name, 'AbortError')
    assert.equal(host.AbortSignal.abort().aborted, true)
    const signal = host.AbortSignal.timeout(5)
    await new Promise((resolve) => signal.addEventListener('abort', resolve))
    assert.equal(signal.reason.name, 'TimeoutError')
})

test('the UTF-8 fallback matches the platform decoder for split, invalid and marked text', () => {
    const samples = [
        new TextEncoder().encode('\ufeffHé 漢字 🐕 end'),
        Uint8Array.of(0xc0, 0xaf, 0x41, 0xed, 0xa0, 0x80, 0xf0, 0x9f, 0x42, 0xe2, 0x82),
        Uint8Array.of(0xf4, 0x90, 0x80, 0x80, 0xff, 0x61),
    ]
    let seed = 7
    for (let round = 0; round < 300; round++) {
        samples.push(Uint8Array.from({ length: 12 }, () => (seed = (seed * 48271) % 2147483647) & 0xff))
    }
    for (const bytes of samples) {
        assert.equal(new Utf8Decoder().decode(bytes), new TextDecoder().decode(bytes))
        const ours = new Utf8Decoder()
        const platform = new TextDecoder()
        for (const byte of bytes) {
            const one = Uint8Array.of(byte)
            assert.equal(ours.decode(one, { stream: true }), platform.decode(one, { stream: true }))
        }
        assert.equal(ours.decode(), platform.decode())
    }
    assert.throws(() => new Utf8Decoder('utf-8', { fatal: true }).decode(Uint8Array.of(0xff)), TypeError)
})
