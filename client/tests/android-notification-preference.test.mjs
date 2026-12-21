import assert from 'node:assert/strict'
import test from 'node:test'
import { androidNotificationPreference } from '../src/androidNotificationPreference.ts'

const off = { status: 'off', permission: 'undetermined', available: true, problem: null }
const on = { ...off, status: 'on', permission: 'granted' }
const unconfigured = { status: 'unconfigured', problem: 'Sample private build error' }
const app = { name: 'Sample distributor', id: 'test.sample.delivery' }
const installed = { distributors: [app] }
const active = { ...installed, selected: app.id }

async function render(state, options, action = 'notifications', choose = false) {
    const reads = []
    const view = await androidNotificationPreference(async name => {
        reads.push(name)
        if (options instanceof Error) throw options
        return options
    }, state, action, choose)
    assert.deepEqual(reads, options ? ['unifiedPushOptions'] : [])
    assert.doesNotMatch(JSON.stringify(view), /Sample private/)
    return view
}

test('Expo remains a one-step opt-in and opening preferences while off does not inspect installed apps', async () => {
    const view = await render(off)
    assert.equal(view.action, 'enableNotifications')
    assert.match(view.note, /permission.*Expo.*identifier/)
    assert.equal(view.alternative, 'unified')
    assert.equal(view.distributors, undefined)
    const enabled = await render(on, { distributors: [] }, 'enableNotifications')
    assert.match(enabled.delivery, /Expo/)
    assert.equal(enabled.action, 'disableNotifications')
    assert.equal(enabled.alternative, undefined)
})

test('an explicit choice can discover installed apps without Expo or a default distributor', async () => {
    for (const state of [unconfigured, { ...off, available: false }, off]) {
        const initial = await render(state)
        if (state !== off) assert.equal(initial.action, undefined)
        assert.equal(initial.alternative, 'unified')
        const view = await render(state, installed, 'notifications', true)
        assert.deepEqual(view.distributors, [app])
        assert.match(view.note, /encrypted.*without message text/)
        assert.equal(view.action, undefined)
        assert.equal(view.alternative, 'default')
    }
})

test('empty, unavailable and uncertain choices recover through a read only', async () => {
    const empty = await render(off, { distributors: [] }, 'notifications', true)
    assert.match(empty.title, /No UnifiedPush apps/)
    assert.equal(empty.action, 'notifications')
    for (const options of [
        { ...installed, problem: 'Sample private lookup error' },
        new Error('Sample private error'),
        active,
    ]) {
        const view = await render(off, options, 'notifications', true)
        assert.equal(view.action, 'notifications')
        assert.equal(view.distributors, undefined)
        assert.equal(view.error, true)
    }
})

test('an active distributor must be turned off before switching even after a block or uninstall', async () => {
    const missing = { selected: app.id, distributors: [], problem: 'Sample private error' }
    for (const options of [active, missing, new Error('Sample private error')]) {
        const state = options === missing ? { ...on, problem: missing.problem } : on
        const view = await render(state, options, 'notifications', true)
        assert.equal(view.action, 'disableNotifications')
        assert.equal(view.alternative, undefined)
        assert.equal(view.distributors, undefined)
        if (options === active) assert.match(view.delivery, /UnifiedPush via Sample distributor/)
        else assert.equal(view.recheck, true)
        if (options === missing) assert.match(view.title, /missing/)
    }
    const blocked = await render({ ...on, permission: 'denied' }, active)
    assert.match(blocked.detail, /Settings.*Apps/)
    assert.equal(blocked.action, 'disableNotifications')
    assert.equal(blocked.recheck, true)
})

test('denial, unconfirmed changes and stale sessions never offer enrollment', async () => {
    for (const view of [
        await render({ ...off, permission: 'denied', problem: 'Sample private denial' }, undefined, 'enableNotifications'),
        await render({ ...off, problem: 'Sample private error' }, undefined, 'enableNotifications'),
        await render(unconfigured, undefined, 'enableNotifications'),
        await render(on, undefined, 'disableNotifications'),
    ]) {
        assert.equal(view.action, 'notifications')
        assert.equal(view.alternative, undefined)
    }
    for (const view of [
        await render({ status: 'signed-out', problem: null }),
        await render(off, new Error('The session changed. Try again.'), 'notifications', true),
        await render(on, new Error('This request belongs to another account.')),
    ]) {
        assert.equal(view.action, undefined)
        assert.equal(view.alternative, undefined)
        assert.equal(view.distributors, undefined)
    }
})

test('successful removal checks Expo availability before offering another opt-in', async () => {
    for (const fresh of [off, unconfigured, new Error('The session changed. Try again.')]) {
        const reads = []
        const view = await androidNotificationPreference(async action => {
            reads.push(action)
            if (fresh instanceof Error) throw fresh
            return fresh
        }, { ...off, permission: 'granted' }, 'disableNotifications', false)
        assert.deepEqual(reads, ['notifications'])
        assert.equal(view.action, fresh === off ? 'enableNotifications' : undefined)
        if (fresh instanceof Error) assert.equal(view.alternative, undefined)
    }
})
