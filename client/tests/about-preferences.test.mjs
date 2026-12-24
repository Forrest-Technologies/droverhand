import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import client from '../package.json' with { type: 'json' }
import { browserDraftStore } from '../src/browserLiveEntry.ts'
import { appleDeviceStore } from '../src/appleLiveEntry.ts'
import { androidDeviceStore } from '../src/androidLiveEntry.ts'
import { createChatTyping, handleTyping } from '../src/chatTyping.ts'
import { buildInfo, keyboardShortcuts, notices } from '../src/deviceSettings.web.ts'
import { defaults, sendGesture } from '../src/typing.ts'
import { noticeBlocks } from '../src/noticeText.ts'
import { memoryStore } from '../src/session.ts'

test('About reads the browser version, bundle hash and packaged notice text without credentials', async t => {
    const text = execFileSync('python3', [fileURLToPath(new URL('../audit/npm_notices.py', import.meta.url))], {
        encoding: 'utf8',
    })
    const hash = createHash('sha256').update('Sample browser bundle').digest('hex')
    const resources = new Map([
        ['/manifest.json', Response.json({ files: { 'app.js': hash } })],
        ['/THIRD-PARTY-NOTICES.txt', new Response(text)],
    ])
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(options.credentials, 'omit')
        assert.equal(options.redirect, 'error')
        return resources.get(url)
    })
    assert.deepEqual(await buildInfo(), { version: client.version, build: hash.slice(0, 12) })
    assert.equal(await notices(), text)
    resources.set('/manifest.json', Response.json({ files: { 'app.js': 'bad' } }))
    resources.set('/THIRD-PARTY-NOTICES.txt', new Response('<html>', { headers: { 'content-type': 'text/html' } }))
    await assert.rejects(buildInfo())
    await assert.rejects(notices())
})

test('only keyboard hosts offer plain Enter and no shortcut submits IME or multiline input', () => {
    const key = { key: 'Enter' }
    assert.ok(keyboardShortcuts())
    assert.ok(sendGesture(key, defaults.shortcut))
    assert.ok(!sendGesture(key, 'Modified'))
    for (const chord of [{ ctrlKey: true }, { metaKey: true }]) {
        assert.ok(sendGesture({ ...key, ...chord }, 'Modified'))
        assert.ok(!sendGesture({ ...key, ...chord }, 'Button'))
    }
    for (const shortcut of ['Enter', 'Plain', 'Modified', 'Button']) {
        for (const extra of [{ isComposing: true }, { keyCode: 229 }, { shiftKey: true },
            { altKey: true }, { metaKey: true, ctrlKey: true }]) {
            assert.ok(!sendGesture({ ...key, ...extra }, shortcut))
            assert.ok(!sendGesture({ ...key, ctrlKey: true, ...extra }, shortcut))
        }
    }
})

test('legacy and corrupt device choices fall back independently and invalid updates cannot overwrite them', async () => {
    const store = memoryStore()
    const key = 'drover.chat.typing.v1'
    for (const settings of [{ width: 'Wide' }, { width: 'Wide', shortcut: 'broken', statusBar: 'false' }]) {
        await store.set(key, JSON.stringify(settings))
        const typing = createChatTyping(store)
        assert.deepEqual(await typing.read('one'), { ...defaults, width: 'Wide' })
        await assert.rejects(handleTyping(typing, 'one', { shortcut: 'None' }), /shortcut/)
        await assert.rejects(handleTyping(typing, 'one', { statusBar: 0 }), /status bar/)
        assert.equal(await store.get(key), JSON.stringify(settings))
    }
})

test('device preferences survive reopening, busy mode stays personal, and session credentials stay blocked', async () => {
    const values = new Map()
    const storage = {
        getItem: key => values.get(key) ?? null,
        setItem: (key, value) => values.set(key, value),
        removeItem: key => values.delete(key),
    }
    const native = { ...memoryStore(), status: async () => ({ sessionOnly: true, available: false }) }
    for (const open of [() => browserDraftStore(storage), () => appleDeviceStore(native), () => androidDeviceStore(native)]) {
        const store = open()
        await assert.rejects(store.set('drover.native.refresh:sample', 'sample'))
        const saved = await handleTyping(createChatTyping(store), 'one', {
            shortcut: 'Button', statusBar: false, busy: 'steer', layout: 'Document',
        })
        assert.equal(saved.statusBar, false)
        assert.equal(saved.shortcut, 'Button')
        assert.deepEqual(await createChatTyping(open()).read('one'), saved)
        assert.deepEqual(await createChatTyping(open()).read('two'), { ...saved, busy: 'queue' })
    }
    assert.deepEqual([...values.keys()], ['drover.chat.typing.v1', 'drover.chat.busy.v1:one'])
})

test('each send shortcut is kept', async () => {
    const store = memoryStore()
    for (const shortcut of ['Plain', 'Modified', 'Button', 'Enter']) {
        await handleTyping(createChatTyping(store), 'one', { shortcut })
        assert.equal((await createChatTyping(store).read('one')).shortcut, shortcut)
    }
})

test('large native notices preserve every line and Unicode character across selectable blocks', () => {
    const source = 'a'.repeat(4095) + '𐐀' + 'Sample copyright © 2026\n'.repeat(80000)
    const blocks = noticeBlocks(source)
    assert.equal(blocks.join(''), source)
    assert.ok(blocks.every(block => block.length <= 4096 && block.isWellFormed()))
    assert.ok(blocks[1].endsWith('\n'))
})
