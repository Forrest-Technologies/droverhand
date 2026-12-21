import test from 'node:test'
import assert from 'node:assert/strict'
import { createAppleEntryTransport, appleDeviceStore } from '../src/appleLiveEntry.ts'

function memoryStorage(sessionOnly = false) {
    const values = new Map()
    return {
        async status() {
            return { available: !sessionOnly, sessionOnly }
        },
        async get(key) {
            return values.get(key) ?? null
        },
        async set(key, value) {
            values.set(key, value)
        },
        async remove(key) {
            values.delete(key)
        },
        async clearPrefix(prefix) {
            for (const key of Array.from(values.keys())) {
                if (key.startsWith(prefix)) values.delete(key)
            }
        },
        values,
    }
}

test('Apple entry uses the shared client and does not invent a sample origin', async () => {
    let fetched = 0
    const transport = createAppleEntryTransport({
        secureStorage: memoryStorage(),
        fetch: async () => {
            fetched += 1
            throw new Error('themes does not use the network')
        },
        attachmentFetch: async () => {
            throw new Error('themes does not upload a file')
        },
    })
    assert.equal(await transport('address'), null)
    const themes = await transport('themes')
    assert.equal(themes[0].id, 'daybreak')
    await assert.rejects(() => transport('attach', { space: 's', account: 'a' }), /Sign in before continuing/)
    assert.equal(fetched, 0)
})

test('Apple entry fails closed when appleFetch is missing', () => {
    assert.throws(
        () =>
            createAppleEntryTransport({
                secureStorage: memoryStorage(),
            }),
        /Apple streaming HTTP is unavailable/,
    )
})

test('Apple entry fails closed when appleAttachmentFetch is missing', () => {
    assert.throws(
        () =>
            createAppleEntryTransport({
                secureStorage: memoryStorage(),
                fetch: async () => {
                    throw new Error('JSON fetch is not enough for attachments')
                },
            }),
        /Apple attachment HTTP is unavailable/,
    )
})

test('session-only Keychain storage is not treated as a saved secret', async () => {
    const storage = memoryStorage(true)
    const store = appleDeviceStore(storage)
    await assert.rejects(() => store.set('drover.native.refresh:https://example.test/', 'refresh-token'), /unavailable/)
    assert.equal(storage.values.size, 0)
    assert.equal(await store.get('drover.native.refresh:https://example.test/'), null)
})

test('persistent Keychain storage keeps the device secret', async () => {
    const storage = memoryStorage(false)
    const store = appleDeviceStore(storage)
    await store.set('drover.native.refresh:https://example.test/', 'refresh-token')
    assert.equal(await store.get('drover.native.refresh:https://example.test/'), 'refresh-token')
    await store.remove('drover.native.refresh:https://example.test/')
    assert.equal(await store.get('drover.native.refresh:https://example.test/'), null)
})

test('session-only Apple hosts retain drafts until sign-out', async () => {
    const { createLocalStore } = await import('../src/localScope.ts')
    const storage = memoryStorage(true)
    const store = appleDeviceStore(storage)
    const scope = { origin: 'https://example.test', userId: 'u', spaceId: 's', threadId: 't' }
    const local = createLocalStore(store)
    await local.write(scope, 'draft', 'Sample draft')
    assert.equal(await local.read(scope, 'draft'), 'Sample draft')
    await local.forget(scope.origin, scope.userId)
    assert.equal(await local.read(scope, 'draft'), null)
    assert.equal(storage.values.size, 0)
})

test('a write that falls back to session-only storage is not treated as saved', async () => {
    const storage = memoryStorage(false)
    const original = storage.set.bind(storage)
    storage.set = async (key, value) => {
        await original(key, value)
        storage.status = async () => ({ available: false, sessionOnly: true })
    }
    const store = appleDeviceStore(storage)
    await assert.rejects(() => store.set('drover.native.refresh:https://example.test/', 'refresh-token'), /unavailable/)
})

test('a locked Apple store refuses secret writes without looking session-only', async () => {
    const storage = memoryStorage(false)
    storage.status = async () => ({ available: false, sessionOnly: false })
    const store = appleDeviceStore(storage)
    await assert.rejects(() => store.set('drover.native.refresh:https://example.test/', 'refresh-token'), /unavailable/)
    await assert.rejects(() => store.set('drover.local.v1:https://example.test:u:index', '[]'), /unavailable/)
    assert.equal(storage.values.size, 0)
})

test('Apple live entry keeps push unconfigured until the host supplies a project', async () => {
    const transport = createAppleEntryTransport({
        secureStorage: memoryStorage(),
        fetch: async () => {
            throw new Error('notifications does not use the network')
        },
        attachmentFetch: async () => {
            throw new Error('notifications does not upload a file')
        },
    })
    const status = await transport('notifications')
    assert.equal(status.status, 'unconfigured')
    const enabled = await transport('enableNotifications')
    assert.equal(enabled.status, 'unconfigured')
})

test('Apple live entry keeps sharing off until the host supplies a share port', async () => {
    const closed = createAppleEntryTransport({
        secureStorage: memoryStorage(),
        fetch: async () => {
            throw new Error('sharing does not use JSON fetch')
        },
        attachmentFetch: async () => {
            throw new Error('sharing does not upload until review')
        },
    })
    assert.equal(closed.sharing, undefined)
    const open = createAppleEntryTransport({
        secureStorage: memoryStorage(),
        fetch: async () => {
            throw new Error('sharing does not use JSON fetch')
        },
        attachmentFetch: async () => {
            throw new Error('sharing does not upload until review')
        },
        sharing: {
            listen: () => () => {},
            take: async () => null,
            cancelRead() {},
            reset() {},
            send: async () => {},
        },
    })
    assert.equal(typeof open.sharing?.watch, 'function')
    assert.equal(typeof open.sharing?.share, 'function')
})

test('Apple origin restore keys stay refused while storage is session-only', async () => {
    const storage = memoryStorage(true)
    const store = appleDeviceStore(storage)
    await assert.rejects(() => store.set('drover.native.origin', 'https://example.test'), /unavailable/)
    assert.equal(storage.values.size, 0)
})
