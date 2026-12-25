import assert from 'node:assert/strict'
import test from 'node:test'
import { createDraftSaver } from '../src/chatDraft.ts'

test('rapid typing coalesces into one debounced save instead of queueing per keystroke', async () => {
    let now = 0
    let timers = []
    const textWrites = []
    const textResults = []

    const saver = createDraftSaver({
        after(ms, run) {
            const entry = { at: now + ms, run, cancelled: false }
            timers.push(entry)
            return () => {
                entry.cancelled = true
            }
        },
        saveText: async (text) => {
            textWrites.push(text)
        },
        saveParts: async () => {},
        onTextResult: (ok) => textResults.push(ok),
        onPartsResult: () => {},
        textDelayMs: 150,
    })

    function advance(ms) {
        now += ms
        while (true) {
            timers.sort((a, b) => a.at - b.at)
            const next = timers.find((t) => !t.cancelled && t.at <= now)
            if (!next) break
            next.cancelled = true
            next.run()
        }
        timers = timers.filter((t) => !t.cancelled)
    }

    for (const prefix of ['H', 'He', 'Hel', 'Hell', 'Hello']) {
        saver.scheduleText(prefix)
        advance(40)
    }
    assert.deepEqual(textWrites, [])
    advance(150)
    await Promise.resolve()
    assert.deepEqual(textWrites, ['Hello'])
    assert.deepEqual(textResults, [true])
})

test('cancelPending drops unsent keystroke timers so send is not blocked', async () => {
    let timers = []
    const textWrites = []
    const saver = createDraftSaver({
        after(ms, run) {
            const entry = { run, cancelled: false }
            timers.push(entry)
            return () => {
                entry.cancelled = true
            }
        },
        saveText: async (text) => {
            textWrites.push(text)
        },
        saveParts: async () => {},
        onTextResult: () => {},
        onPartsResult: () => {},
        textDelayMs: 150,
    })

    saver.scheduleText('Draft before send')
    saver.cancelPending()
    for (const entry of timers) if (!entry.cancelled) entry.run()
    await Promise.resolve()
    assert.deepEqual(textWrites, [])
})

test('edits made during an in-flight write coalesce into one follow-up save, and flush writes immediately', async () => {
    const writes = []
    const gates = []
    const results = []
    const saver = createDraftSaver({
        after(_ms, run) {
            return () => {
                void run
            }
        },
        saveText: async (text) => {
            writes.push(text)
            const gate = Promise.withResolvers()
            gates.push(gate)
            await gate.promise
        },
        saveParts: async () => {},
        onTextResult: (ok) => results.push(ok),
        onPartsResult: () => {},
        textDelayMs: 150,
    })

    saver.scheduleText('One')
    saver.flush()
    assert.deepEqual(writes, ['One'])

    saver.scheduleText('One two')
    saver.scheduleText('One two three')
    saver.flush()
    assert.deepEqual(writes, ['One'])

    gates[0].resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
    assert.deepEqual(writes, ['One', 'One two three'])

    // Dispose after scheduling another write flushes without firing callbacks on unmounted UI.
    saver.scheduleText('Final')
    saver.dispose()
    gates[1].resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
    assert.deepEqual(results, [true])
})

test('leaving queues the final text and removal of a bot mark behind outstanding saves', async () => {
    const saved = []
    const gate = Promise.withResolvers()
    let tail = gate.promise
    const write = value => tail = tail.then(() => { saved.push(value) })
    const saver = createDraftSaver({
        after: () => assert.fail('unexpected timer'),
        saveText: write,
        saveParts: write,
        onTextResult: () => assert.fail('unmounted'),
        onPartsResult: () => assert.fail('unmounted'),
        textDelayMs: 0,
    })
    saver.scheduleText('@Scout')
    saver.scheduleParts('marked')
    saver.scheduleText('@Scout as plain text')
    saver.scheduleParts('')
    saver.dispose()
    const reopened = tail.then(() => saved.slice())
    gate.resolve()
    assert.deepEqual(await reopened, ['@Scout', 'marked', '@Scout as plain text', ''])
})
