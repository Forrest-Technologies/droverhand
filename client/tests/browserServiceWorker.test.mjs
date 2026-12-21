import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const source = fs
    .readFileSync(path.join(root, 'browser/service-worker.js'), 'utf8')
    .replaceAll('__DROVER_SHELL_VERSION__', 'sample-version')

function workerWorld({ fetchImpl, cachesImpl } = {}) {
    const listeners = new Map()
    const stored = cachesImpl ?? memoryCaches()
    const self = {
        location: { origin: 'https://drover.example' },
        clients: { claim: async () => {} },
        skipWaitingCalls: 0,
        skipWaiting() {
            this.skipWaitingCalls += 1
            return Promise.resolve()
        },
        addEventListener(type, handler) {
            listeners.set(type, handler)
        },
    }
    const context = {
        self,
        caches: stored,
        fetch: fetchImpl ?? (async () => new Response('network', { status: 200 })),
        Request,
        Response,
        URL,
        Promise,
    }
    vm.runInNewContext(source, context)
    return { self, listeners, caches: stored }
}

function memoryCaches() {
    const stores = new Map()
    return {
        stores,
        async open(name) {
            if (!stores.has(name)) stores.set(name, new Map())
            const store = stores.get(name)
            return {
                async addAll(requests) {
                    for (const request of requests) {
                        store.set(new URL(request.url, 'https://drover.example').href, new Response('shell'))
                    }
                },
                async put(key, response) {
                    store.set(typeof key === 'string' ? key : key.url, response)
                },
                async match(key) {
                    const href = typeof key === 'string' ? key : key.url
                    return store.get(href)
                },
            }
        },
        async keys() {
            return [...stores.keys()]
        },
        async delete(name) {
            return stores.delete(name)
        },
    }
}

async function dispatch(listeners, type, event) {
    const pending = []
    const handler = listeners.get(type)
    assert.equal(typeof handler, 'function', type)
    handler({
        ...event,
        waitUntil(promise) {
            pending.push(promise)
        },
    })
    await Promise.all(pending)
}

test('install stores the shell and does not take over', async () => {
    const world = workerWorld()
    await dispatch(world.listeners, 'install', {})
    assert.equal(world.self.skipWaitingCalls, 0)
    assert.deepEqual(await world.caches.keys(), ['drover-shell-sample-version'])
})

test('SKIP_WAITING is the only message that lets a waiting worker take over', async () => {
    const world = workerWorld()
    const origin = world.self.location.origin
    const data = { type: 'SKIP_WAITING' }
    for (const other of [undefined, '', 'null', 'https://drover.example.invalid', 'http://drover.example']) {
        await dispatch(world.listeners, 'message', { origin: other, data })
    }
    await dispatch(world.listeners, 'message', { origin, data: { type: 'OTHER' } })
    assert.equal(world.self.skipWaitingCalls, 0)
    await dispatch(world.listeners, 'message', { origin, data })
    assert.equal(world.self.skipWaitingCalls, 1)
})

test('activate drops old shells and leaves unrelated caches', async () => {
    const caches = memoryCaches()
    await caches.open('drover-shell-old')
    await caches.open('drover-push-moved')
    const world = workerWorld({ cachesImpl: caches })
    await dispatch(world.listeners, 'install', {})
    await dispatch(world.listeners, 'activate', {})
    assert.deepEqual((await caches.keys()).sort(), ['drover-push-moved', 'drover-shell-sample-version'])
})

test('the worker never answers API, health, preview, or another origin', async () => {
    const world = workerWorld()
    const answered = []
    for (const url of [
        'https://drover.example/api/session',
        'https://drover.example/health/live',
        'https://drover.example/preview/file',
        'https://other.example/app.js',
    ]) {
        world.listeners.get('fetch')({
            request: new Request(url),
            respondWith() {
                answered.push(url)
            },
        })
    }
    assert.deepEqual(answered, [])
})

test('a chat address is a page navigation and falls back to the stored shell offline', async () => {
    const world = workerWorld({
        fetchImpl: async () => {
            throw new Error('offline')
        },
    })
    await dispatch(world.listeners, 'install', {})
    let answered
    world.listeners.get('fetch')({
        request: new Request('https://drover.example/chats/11111111-1111-1111-1111-111111111111', {
            headers: { accept: 'text/html' },
        }),
        respondWith(promise) {
            answered = promise
        },
    })
    const response = await answered
    assert.equal(await response.text(), 'shell')
})
