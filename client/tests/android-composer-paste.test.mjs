import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createComposerTransfers } from '../src/androidComposerPaste.ts'

// Pins the Kotlin and JS halves of composer image paste on Android, so a rename on one side
// fails offline. Behaviour of the ticket rules lives in the Kotlin tests and android-files.test.mjs.
const root = resolve(import.meta.dirname, '..')
const native = resolve(root, 'android/app/src/main/java/com/forresttechnologies/drover/react')
const readNative = (name) => readFileSync(resolve(native, name), 'utf8').replace(/\r\n/g, '\n')
const readSrc = (name) => readFileSync(resolve(root, 'src', name), 'utf8').replace(/\r\n/g, '\n')

const module = readNative('DroverModule.kt')
const paste = readNative('ComposerPaste.kt')
const bridge = readSrc('bridge.android.ts') + readSrc('androidComposerPaste.ts')
const composer = readSrc('ChatComposer.tsx')

test('the Drover module exports the paste methods the bridge calls', () => {
    assert.match(module, /@ReactMethod\s+fun setPasteSession\(session: Int, tag: Int\)/)
    assert.match(module, /@ReactMethod\s+fun takePaste\(ticket: Int, promise: Promise\)/)
    assert.match(bridge, /native\.setPasteSession\(session, tag\)/)
    assert.match(bridge, /native\.takePaste!\(ticket\)/)
})

test('both sides name the composerPaste event and carry the session with it', () => {
    assert.match(module, /emitEvent\("composerPaste"/)
    assert.match(module, /putInt\("session", session\)/)
    assert.match(bridge, /addListener\('composerPaste'/)
    assert.match(bridge, /event\.session !== session/)
})

test('paste turns off with the composer and only the newest session may turn it off', () => {
    assert.match(bridge, /if \(session === latest\) native\.setPasteSession\?\.\(0, tag\)/)
    assert.match(module, /if \(session != 0\) attachPasteField\(session, tag, 0\)/)
    assert.match(module, /ViewCompat\.setOnReceiveContentListener\(field, null, null\)/)
    assert.match(module, /UiThreadUtil\.runOnUiThread \{ detachPasteField\(\) \}/)
})

test('the listener takes pictures only, leaves text to the field and never reads the clipboard', () => {
    assert.match(paste, /if \(offered\.none \{ it\.startsWith\("image\/"\) \}\) return payload/)
    assert.match(paste, /payload\.partition\(Predicate<ClipData\.Item> \{ it\.uri != null \}\)/)
    assert.match(paste, /return rest/)
    for (const source of [module, paste]) assert.doesNotMatch(source, /primaryClip|getPrimaryClip|addPrimaryClipChangedListener/)
})

test('a pasted address must be a content address of another app', () => {
    assert.match(module, /isForeignContent\(uri\.scheme, uri\.authority, reactContext\.packageName\)/)
})

test('an image pasted on Android keeps the keyboard and shows the thumbnail like iOS', () => {
    assert.match(composer, /const imagePaste = \(Platform\.OS === 'ios' \|\| Platform\.OS === 'android'\) && ticket !== undefined/)
})

function host() {
    const calls = []
    const listeners = new Map()
    let next = 0
    const events = {
        addListener(name, listener) {
            const id = ++next
            listeners.set(id, { name, listener })
            return { remove: () => listeners.delete(id) }
        },
    }
    const native = { setPasteSession: (session, tag) => calls.push([session, tag]) }
    const emit = (value) => {
        for (const { name, listener } of [...listeners.values()]) if (name === 'composerPaste') listener(value)
    }
    return { calls, listeners, events, native, emit, tagOf: (field) => field.tag ?? null }
}

test('a composer hears its own tickets and problems and nobody else’s', () => {
    const h = host()
    const composerTransfers = createComposerTransfers(h)
    const heard = []
    const stop = composerTransfers((ticket, problem) => heard.push([ticket, problem]), { tag: 7 })
    assert.deepEqual(h.calls, [[1, 7]])
    h.emit({ session: 1, ticket: 5 })
    h.emit({ session: 1, problem: 'Paste one image at a time.' })
    h.emit({ session: 2, ticket: 6 })
    h.emit({ session: 1 })
    h.emit(null)
    assert.deepEqual(heard, [[5, undefined], [undefined, 'Paste one image at a time.']])
    stop()
    assert.deepEqual(h.calls, [[1, 7], [0, 7]])
    assert.equal(h.listeners.size, 0)
})

test('a newer composer keeps paste on when the older one cleans up late', () => {
    const h = host()
    const composerTransfers = createComposerTransfers(h)
    const first = []
    const second = []
    const stopFirst = composerTransfers((ticket) => first.push(ticket), { tag: 7 })
    const stopSecond = composerTransfers((ticket) => second.push(ticket), { tag: 7 })
    stopFirst()
    assert.deepEqual(h.calls, [[1, 7], [2, 7]])
    h.emit({ session: 2, ticket: 9 })
    h.emit({ session: 1, ticket: 8 })
    assert.deepEqual(first, [])
    assert.deepEqual(second, [9])
    stopSecond()
    assert.deepEqual(h.calls.at(-1), [0, 7])
})

test('without a mounted field or a host module there is nothing to listen to', () => {
    const h = host()
    const composerTransfers = createComposerTransfers(h)
    composerTransfers(() => {}, undefined)()
    composerTransfers(() => {}, {})()
    assert.deepEqual(h.calls, [])
    assert.equal(h.listeners.size, 0)
    createComposerTransfers({ ...h, native: {} })(() => {}, { tag: 3 })()
    createComposerTransfers({ ...h, native: undefined })(() => {}, { tag: 3 })()
    createComposerTransfers({ ...h, events: undefined })(() => {}, { tag: 3 })()
    assert.deepEqual(h.calls, [])
})
