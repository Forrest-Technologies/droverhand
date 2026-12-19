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
