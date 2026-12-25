import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import vm from 'node:vm'

const source = readFileSync(resolve(import.meta.dirname, '../browser/pushWorker.js'), 'utf8')
const origin = 'https://app.example'
const userId = '11111111-1111-4111-8111-111111111111'
const otherId = '22222222-2222-4222-8222-222222222222'
const threadId = '33333333-3333-4333-8333-333333333333'
const spaceId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const endpoint = 'https://push.example.test/device-a'

function worker(options = {}) {
    const listeners = new Map()
    const shown = []
    const opened = []
    const navigated = []
    const fetches = []
    let subscription = options.subscription === undefined ? { endpoint, unsubscribe: async () => true } : options.subscription
    const self = {
        location: { origin },
        caches: { async open(name) {
            assert.equal(name, 'drover-notification-settings')
            return { async match(path) {
                assert.equal(path, '/notification-content/' + userId)
                return options.level ? { text: async () => options.level } : undefined
            } }
        } },
        registration: {
            pushManager: {
                async getSubscription() {
                    return subscription
                },
            },
            async showNotification(title, init) {
                shown.push({ title, init })
            },
        },
        clients: {
            async matchAll() {
                return options.windows ?? []
            },
            async openWindow(url) {
                opened.push(url)
                return { focus() {} }
            },
        },
        addEventListener(type, listener) {
            listeners.set(type, listener)
        },
    }
    const fetchImpl = async (url, init = {}) => {
        fetches.push({ url: String(url), headers: init.headers ?? {}, credentials: init.credentials })
        if (options.fetch) return options.fetch(url, init)
        const path = String(url)
        if (path.startsWith('/api/push/wake')) {
            if (options.wakeStatus) return json(options.wakeStatus, { title: 'refused' })
            return json(200, {
                body: 'Ada finished.',
                ...options.content,
                threadId,
                spaceId,
                notifies: options.notifies ?? true,
            })
        }
        if (path === '/api/session') {
            if (options.signedOut) return json(401, { title: 'Sign in again.' })
            return json(200, { userId: options.sessionUser ?? userId })
        }
        if (path === `/api/spaces/${spaceId}/threads/${threadId}`) {
            if (options.forbidThread) return json(404, { title: 'Missing.' })
            return json(200, { id: threadId })
        }
        return json(404, { title: 'Missing.' })
    }
    vm.runInNewContext(source, {
        self,
        notificationHeads: ['head'],
        fetch: fetchImpl,
        URL,
        URLSearchParams,
        console,
    })
    return {
        shown,
        opened,
        navigated,
        fetches,
        async push(payload) {
            const pending = []
            listeners.get('push')({
                data: payload === undefined ? null : { json: () => payload },
                waitUntil(promise) {
                    pending.push(promise)
                },
            })
            await Promise.all(pending)
        },
        async click(data, extras = {}) {
            const pending = []
            listeners.get('notificationclick')({
                action: extras.action ?? '',
                notification: {
                    data,
                    close() {},
                },
                waitUntil(promise) {
                    pending.push(promise)
                },
            })
            await Promise.all(pending)
        },
        drop() {
            subscription = null
        },
    }
}

function json(status, value) {
    return {
        ok: status >= 200 && status < 300,
        status,
        async json() {
            return value
        },
    }
}

test('the fragment is classic script and does not register a worker', () => {
    assert.equal(source.includes('import '), false)
    assert.equal(source.includes('export '), false)
    assert.equal(source.includes('serviceWorker.register'), false)
    assert.match(source, /addEventListener\('push'/)
    assert.match(source, /addEventListener\('notificationclick'/)
})

test('a valid wake asks this origin and stores only authorized chat data', async () => {
    const current = worker()
    await current.push({ kind: 'run.finished', thread: threadId, user: userId, url: 'https://evil.example' })
    const data = { threadId, spaceId, kind: 'run.finished', user: userId }
    // The notification options come from a separate VM realm.
    assert.deepEqual(JSON.parse(JSON.stringify(current.shown)), [{
        title: 'DroverHand',
        init: { lang: 'en', body: 'Ada finished.', tag: threadId, renotify: true, data },
    }])
    const query = new URLSearchParams({ kind: data.kind, thread: threadId, user: userId })
    assert.equal(current.fetches[0].url, '/api/push/wake?' + query)
    assert.equal(current.fetches[0].headers['Push-Endpoint'], endpoint)
})

test('invalid payloads, missing recipients, and refused wakes show nothing useful', async () => {
    const invalid = worker()
    await invalid.push({ kind: 'run.finished', thread: 'nope', user: userId, url: 'https://evil.example' })
    assert.equal(invalid.fetches.length, 0)
    assert.equal(invalid.shown[0].init.body, 'Something changed. Open DroverHand to see it.')
    assert.equal(JSON.stringify(invalid.shown[0].init.data), '{}')

    const missing = worker({ subscription: null })
    await missing.push({ kind: 'run.finished', thread: threadId, user: userId })
    assert.equal(missing.shown.length, 0)

    const forbidden = worker({ wakeStatus: 403 })
    await forbidden.push({ kind: 'run.finished', thread: threadId, user: userId })
    assert.equal(forbidden.shown.length, 0)

    const other = worker({ wakeStatus: 409 })
    await other.push({ kind: 'run.finished', thread: threadId, user: otherId })
    assert.equal(other.shown.length, 0)

    const muted = worker({ notifies: false })
    await muted.push({ kind: 'run.finished', thread: threadId, user: userId })
    assert.equal(muted.shown.length, 0)
})

test('notification clicks open only an authorized same-origin chat route', async () => {
    const current = worker()
    await current.click({
        threadId,
        spaceId,
        user: userId,
        url: 'https://evil.example/phish',
        path: '/admin',
    })
    assert.deepEqual(current.opened, [`${origin}/chats/${threadId}`])

    const foreign = worker()
    await foreign.click({ threadId, spaceId, user: userId, url: 'https://evil.example/chats/' + threadId })
    assert.deepEqual(foreign.opened, [`${origin}/chats/${threadId}`])

    const unsigned = worker({ signedOut: true })
    await unsigned.click({ threadId, spaceId, user: userId })
    assert.deepEqual(unsigned.opened, [])

    const mismatch = worker({ sessionUser: otherId })
    await mismatch.click({ threadId, spaceId, user: userId })
    assert.deepEqual(mismatch.opened, [])

    const forbidden = worker({ forbidThread: true })
    await forbidden.click({ threadId, spaceId, user: userId })
    assert.deepEqual(forbidden.opened, [])

    const injected = worker()
    await injected.click({ threadId: '../admin', spaceId, user: userId, url: `${origin}/chats/${threadId}` })
    assert.deepEqual(injected.opened, [])
})

test('an open same-origin window is navigated only to the authorized chat', async () => {
    const navigated = []
    const current = worker({
        windows: [
            {
                url: `${origin}/settings`,
                async navigate(url) {
                    navigated.push(url)
                    return this
                },
                focus() {},
            },
        ],
    })
    await current.click({ threadId, spaceId, user: userId })
    assert.deepEqual(navigated, [`${origin}/chats/${threadId}`])
    assert.deepEqual(current.opened, [])
})

test('only detailed alerts show sanitized reply or approval previews and never arbitrary images', async () => {
    const content = { botName: 'Ada', botId: otherId, replyText: 'Ready\n\u202enow', approvalTool: 'Send email', icon: 'https://example.invalid/' }
    for (const [level, title, body] of [
        ['private', 'DroverHand', 'Something changed. Open DroverHand to see it.'],
        [undefined, 'Ada', 'Your reply is ready.'],
        ['detailed', 'Ada', 'Ready now'],
    ]) {
        const current = worker({ level, content })
        await current.push({ kind: 'run.finished', thread: threadId, user: userId })
        const notice = current.shown[0]
        assert.equal(notice.title, title)
        assert.equal(notice.init.body, body)
        assert.equal(notice.init.icon, level === 'private' ? undefined : 'head')
        assert.doesNotMatch(JSON.stringify(notice.init.data), /Ada|Ready|Send email/)
    }
    const current = worker({ level: 'detailed', content })
    await current.push({ kind: 'approval.waiting', thread: threadId, user: userId })
    await current.push({ kind: 'secret_input.waiting', thread: threadId, user: userId })
    assert.equal(current.shown[0].init.body, 'Review Send email')
    assert.doesNotMatch(current.shown[1].init.body, /Ready|Send email/)
})

test('a personal title stays out of standard alerts and never gets a bot portrait', async () => {
    const content = { botName: 'Your chats', botId: spaceId, conversationTitle: 'Weekend trails' }
    for (const [level, title] of [[undefined, 'Your chats'], ['detailed', content.conversationTitle]]) {
        const current = worker({ level, content })
        await current.push({ kind: 'run.finished', thread: threadId, user: userId })
        assert.equal(current.shown[0].title, title)
        assert.equal(current.shown[0].init.icon, undefined)
    }
})
