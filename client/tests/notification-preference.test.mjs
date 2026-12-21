import assert from 'node:assert/strict'
import test from 'node:test'
import { notificationPreference, notificationFailure } from '../src/notificationPreference.ts'

const off = { status: 'off', available: true, permission: 'undetermined', problem: null }
const on = { ...off, status: 'on', permission: 'granted' }

test('device permission alone is not consent for this account', () => {
    for (const permission of ['undetermined', 'granted']) {
        const view = notificationPreference({ ...off, permission })
        assert.match(view.title, /Off/)
        assert.match(view.detail, /any space on this server/)
        assert.equal(view.action, 'enableNotifications')
    }
    const view = notificationPreference(on)
    assert.match(view.title, /On/)
    assert.equal(view.action, 'disableNotifications')
})

test('unconfigured, signed-out and unsupported hosts offer no permission request', () => {
    for (const [state, hint] of [
        [{ ...off, status: 'unconfigured' }, /mobile app/],
        [{ ...off, status: 'signed-out' }, /Sign in/],
        [{ ...off, available: false }, /device/],
        [{ ...off, permission: 'unavailable' }, /device/],
    ]) {
        const view = notificationPreference(state)
        assert.equal(view.action, undefined)
        assert.match(view.detail, hint)
    }
})

test('denied permission gives device instructions and a read-only recheck', () => {
    const view = notificationPreference({ ...off, permission: 'denied', problem: 'Sample host error' })
    assert.match(view.detail, /device settings/)
    assert.equal(view.action, 'notifications')
    assert.equal(notificationPreference({ status: 'off', problem: null }).action, 'notifications')
})

test('an existing opt-in can still be revoked if device permission is blocked or unknown', () => {
    for (const permission of ['undetermined', 'denied', 'unavailable', undefined]) {
        const view = notificationPreference({ ...on, permission })
        assert.equal(view.action, 'disableNotifications')
        assert.doesNotMatch(view.detail, /can receive/)
    }
})

test('failed changes recover through a status check without exposing host errors or repeating consent', () => {
    const reason = 'Sample private host details'
    for (const action of ['notifications', 'enableNotifications', 'disableNotifications']) {
        const view = notificationFailure(action, new Error(reason))
        assert.equal(view.action, 'notifications')
        assert.equal(JSON.stringify(view).includes(reason), false)
        if (action === 'disableNotifications') assert.match(view.detail, /still arrive/)
    }
    const view = notificationPreference({ ...off, problem: reason })
    assert.equal(view.action, 'notifications')
    assert.equal(JSON.stringify(view).includes(reason), false)
})

test('server setup and expired sessions have distinct recovery instructions', () => {
    const setup = notificationFailure('enableNotifications', new Error('This app cannot turn notifications on yet.'))
    assert.match(setup.detail, /server operator/)
    assert.equal(setup.action, 'notifications')
    const signedOut = notificationFailure('notifications', new Error('Sign in before continuing.'))
    assert.match(signedOut.detail, /Sign in/)
    assert.equal(signedOut.action, undefined)
    const stale = notificationFailure('enableNotifications', new Error('This request belongs to another space.'))
    assert.match(stale.detail, /account and space/)
    assert.equal(stale.action, undefined)
})

const browser = (state, action = 'notifications') => notificationPreference(state, action, 'web')

test('browser consent covers this account across spaces and stays separate from Crew mutes', () => {
    for (const permission of ['undetermined', 'granted']) {
        const view = browser({ ...off, permission })
        assert.equal(view.title, 'Off in this browser')
        assert.equal(view.action, 'enableNotifications')
        assert.match(view.detail, /any space on this server/)
        assert.match(view.note, /no message text/)
        assert.equal(view.note.includes('ask for permission'), permission === 'undetermined')
    }
    const enabled = browser(on, 'enableNotifications')
    assert.match(enabled.detail, /your account across all spaces/)
    assert.match(enabled.note, /single bot.*Crew/)
    assert.equal(enabled.action, 'disableNotifications')
    assert.equal(browser({ ...off, permission: 'granted' }, 'disableNotifications').action, 'enableNotifications')
    assert.match(notificationPreference(off).note, /device identifier/)
})

test('browser permission blocks offer site settings and read-only recovery, retaining revocation', () => {
    const denied = browser({ ...off, permission: 'denied', problem: 'Sample refusal' }, 'enableNotifications')
    assert.match(denied.detail, /site settings/)
    assert.equal(denied.action, 'notifications')
    const disabled = browser({ ...off, permission: 'denied' }, 'disableNotifications')
    assert.equal(disabled.title, 'Off in this browser')
    assert.equal(disabled.action, 'notifications')
    for (const permission of ['denied', 'undetermined', 'unavailable', undefined]) {
        const view = browser({ ...on, permission })
        assert.equal(view.action, 'disableNotifications')
        assert.doesNotMatch(view.detail, /can receive/)
        if (permission !== 'unavailable') assert.equal(view.recheck, true)
    }
})

test('web setup, unsupported browsers and missing permissions never offer consent', () => {
    const setup = browser({ status: 'unconfigured', problem: null })
    assert.match(setup.detail, /server operator.*web notifications/)
    assert.equal(setup.action, 'notifications')
    assert.deepEqual(notificationFailure('enableNotifications', new Error('This app cannot turn notifications on yet.'), 'web'), setup)
    for (const state of [{ ...off, available: false }, { ...off, permission: 'unavailable' }]) {
        const view = browser(state)
        assert.match(view.title, /Not supported in this browser/)
        assert.equal(view.action, undefined)
    }
    assert.equal(browser({ status: 'signed-out', problem: null }).action, undefined)
    for (const state of [{ ...off, permission: undefined }, { ...off, available: undefined }, { ...off, permission: 'unknown' }]) {
        assert.equal(browser(state).action, 'notifications')
    }
})

test('web errors and unconfirmed revocation recover by checking status without leaking host details', () => {
    const problem = 'Sample private browser details'
    for (const view of [
        browser({ ...off, problem }),
        browser({ ...off, problem }, 'enableNotifications'),
        browser({ ...on, permission: 'denied', problem }, 'disableNotifications'),
        browser(on, 'disableNotifications'),
        notificationFailure('enableNotifications', new Error(problem), 'web'),
    ]) {
        assert.equal(view.error, true)
        assert.equal(view.action, 'notifications')
        assert.doesNotMatch(JSON.stringify(view), /Sample private|mobile|device/)
    }
    assert.equal(notificationFailure('notifications', new Error('The session changed. Try again.'), 'web').action, undefined)
})
