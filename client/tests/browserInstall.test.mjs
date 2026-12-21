import assert from 'node:assert/strict'
import test from 'node:test'
import { browserInstall, installHelp } from '../src/browserInstall.ts'

function fixture({ standalone = false, display = false } = {}) {
    const media = Object.assign(new EventTarget(), { matches: display })
    const paths = []
    const registration = Object.assign(new EventTarget(), {
        active: {}, installing: null, waiting: null, async update() {},
    })
    const page = Object.assign(new EventTarget(), {
        isSecureContext: true,
        navigator: {
            standalone, userAgent: '', maxTouchPoints: 0,
            serviceWorker: { async getRegistration(path) { paths.push(path); return registration } },
        },
        matchMedia: () => media,
    })
    const app = browserInstall(page)
    function offer(prompt, userChoice) {
        const event = new Event('beforeinstallprompt', { cancelable: true })
        page.dispatchEvent(Object.assign(event, { prompt, userChoice }))
        assert.ok(event.defaultPrevented)
    }
    return { app, page, registration, paths, offer, media }
}

function worker(state = 'installed') {
    const messages = []
    return Object.assign(new EventTarget(), {
        messages, state,
        postMessage(message) { messages.push(message) },
        change(next) { this.state = next; this.dispatchEvent(new Event('statechange')) },
    })
}

test('the install prompt survives a closed About and is consumed once per user decision', async () => {
    const { app, offer, page } = fixture()
    let calls = 0
    const choice = Promise.withResolvers()
    offer(async () => { calls++ }, choice.promise)
    assert.equal(app.snapshot().install, 'available')
    assert.equal(calls, 0)
    const pending = app.install()
    await app.install()
    assert.equal(calls, 1)
    assert.equal(app.snapshot().install, 'asking')
    choice.resolve({ outcome: 'dismissed' })
    await pending
    assert.equal(app.snapshot().install, 'dismissed')
    offer(async () => { throw new Error() })
    await app.install()
    assert.equal(app.snapshot().install, 'failed')
    offer(async () => ({ outcome: 'accepted' }))
    await app.install()
    assert.equal(app.snapshot().install, 'accepted')
    page.dispatchEvent(new Event('appinstalled'))
    assert.equal(app.snapshot().install, 'installed')
})

test('a late prompt result cannot override installation or consume a fresh offer', async () => {
    const { app, offer, page } = fixture()
    offer(async () => ({ outcome: 'dismissed' }))
    const first = app.install()
    offer(async () => ({ outcome: 'accepted' }))
    await first
    assert.equal(app.snapshot().install, 'available')
    const second = app.install()
    page.dispatchEvent(new Event('appinstalled'))
    await second
    assert.equal(app.snapshot().install, 'installed')
})

test('installed windows suppress prompts and manual steps reflect platform and secure context', () => {
    for (const options of [{ standalone: true }, { display: true }]) {
        const { app, offer } = fixture(options)
        offer(async () => ({ outcome: 'accepted' }))
        assert.equal(app.snapshot().install, 'installed')
    }
    const { app, page, media } = fixture()
    assert.equal(app.snapshot().install, 'manual')
    assert.match(installHelp(page), /address bar/)
    page.navigator.userAgent = 'Android'
    assert.match(installHelp(page), /Install app/)
    page.navigator.userAgent = 'iPhone'
    assert.match(installHelp(page), /Share/)
    page.navigator.userAgent = 'Macintosh'
    page.navigator.maxTouchPoints = 5
    assert.match(installHelp(page), /Add to Home Screen/)
    page.isSecureContext = false
    assert.match(installHelp(page), /HTTPS/)
    media.matches = true
    media.dispatchEvent(new Event('change'))
    assert.equal(app.snapshot().install, 'installed')
})

test('missing, denied and unavailable registrations never claim the current version is up to date', async () => {
    const { app, page, registration } = fixture()
    const workers = page.navigator.serviceWorker
    delete page.navigator.serviceWorker
    await app.check()
    assert.equal(app.snapshot().update, 'hidden')
    page.navigator.serviceWorker = { async getRegistration() { throw new Error() } }
    await app.check()
    assert.equal(app.snapshot().update, 'failed')
    page.navigator.serviceWorker = { async getRegistration() {} }
    await app.check()
    assert.equal(app.snapshot().update, 'hidden')
    page.navigator.serviceWorker = workers
    registration.active = null
    registration.installing = worker('installing')
    await app.check()
    assert.equal(app.snapshot().update, 'hidden')
})

test('explicit update checks can recover and discover a waiting update without activating it', async () => {
    const { app, paths, registration } = fixture()
    let checks = 0
    registration.update = async () => { if (++checks === 1) throw new Error() }
    await app.check()
    assert.equal(checks, 0)
    assert.equal(app.snapshot().update, 'idle')
    await app.check(true)
    assert.equal(app.snapshot().update, 'failed')
    await app.check(true)
    assert.equal(app.snapshot().update, 'checked')
    assert.deepEqual(paths, ['/', '/', '/'])
    const next = worker('installing')
    registration.installing = next
    registration.dispatchEvent(new Event('updatefound'))
    app.apply()
    assert.equal(app.snapshot().update, 'checking')
    registration.installing = null
    registration.waiting = next
    next.change('installed')
    assert.equal(app.snapshot().update, 'waiting')
    assert.deepEqual(next.messages, [])
    registration.waiting = null
    next.change('redundant')
    assert.equal(app.snapshot().update, 'failed')
})

test('consent cannot transfer to a replacement worker or send twice during activation', async () => {
    const { app, registration } = fixture()
    const initial = registration.waiting = worker()
    await app.check()
    const next = registration.waiting = worker()
    app.apply()
    assert.deepEqual(initial.messages, [])
    assert.deepEqual(next.messages, [])
    assert.equal(app.snapshot().update, 'waiting')
    app.apply()
    app.apply()
    await app.check()
    assert.equal(app.snapshot().update, 'applying')
    assert.deepEqual(next.messages, [{ type: 'SKIP_WAITING' }])
    registration.waiting = null
    next.change('activated')
    await app.check()
    assert.equal(app.snapshot().update, 'applied')
})

test('a silent worker can be retried only with a fresh click and while still waiting', async context => {
    context.mock.timers.enable({ apis: ['setTimeout'] })
    const { app, registration } = fixture()
    const next = registration.waiting = worker()
    await app.check()
    app.apply()
    context.mock.timers.tick(15000)
    assert.equal(app.snapshot().update, 'retry')
    assert.equal(next.messages.length, 1)
    registration.waiting = null
    app.apply()
    assert.equal(next.messages.length, 1)
    assert.equal(app.snapshot().update, 'idle')
})

test('a late check result cannot erase activation or a replacement update', async () => {
    const { app, registration } = fixture()
    const check = Promise.withResolvers()
    const started = Promise.withResolvers()
    registration.update = () => {
        started.resolve()
        return check.promise
    }
    const pending = app.check(true)
    await started.promise
    const old = registration.waiting = worker()
    registration.dispatchEvent(new Event('updatefound'))
    const next = registration.waiting = worker()
    old.change('redundant')
    assert.equal(app.snapshot().update, 'waiting')
    app.apply()
    assert.equal(next.messages.length, 1)
    registration.waiting = null
    next.change('activated')
    check.resolve()
    await pending
    assert.equal(app.snapshot().update, 'applied')
})
