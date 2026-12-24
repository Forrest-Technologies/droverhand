import assert from 'node:assert/strict'
import test from 'node:test'
import { notificationInvitation, notificationOffer, notificationPreference, notificationFailure, notificationHost } from '../src/notificationPreference.ts'
import { alertState, alertsWhileOpen, sendAlert } from '../src/appAlerts.ts'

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

test('a failed Apple registration says so and can be tried again', () => {
    for (const [message, stage] of [
        ['This device could not register for notifications.', /Apple/],
        ['Notifications could not be turned on for this device.', /server/],
        ['This device did not give a usable installation id.', /save the registration/],
        ['Expo did not issue a notification token.', /Expo/],
        ['Could not reach Expo for notifications.', /reach Expo/],
    ]) {
        const view = notificationFailure('enableNotifications', new Error(message), 'ios')
        assert.match(view.detail, stage)
        assert.equal(view.action, 'enableNotifications')
        assert.equal(view.error, true)
        assert.equal(JSON.stringify(view).includes(message), false)
    }
    const offline = notificationFailure('enableNotifications', new Error('Couldn’t connect. Try again.'))
    assert.match(offline.detail, /connection/)
    assert.equal(offline.action, 'enableNotifications')
    const denied = notificationFailure('enableNotifications', new Error('Notifications are off for DroverHand.'), 'ios')
    assert.match(denied.detail, /Settings/)
    assert.equal(denied.action, 'notifications')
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

test('only a configured native opt-in explains private status and how to review an alert', () => {
    assert.equal(notificationHost('web', false), 'web')
    assert.equal(notificationHost('ios', true), 'mac')
    assert.equal(notificationHost('ios', false), 'ios')
    assert.equal(notificationHost('android', false), 'android')
    for (const host of ['ios', 'mac', 'android']) {
        const consent = notificationPreference(off, 'notifications', host)
        assert.match(consent.note, /permission.*device identifier/)
        assert.doesNotMatch(notificationPreference({ ...off, permission: 'granted' }, 'notifications', host).note, /permission/)
        const enabled = notificationPreference(on, 'enableNotifications', host)
        assert.match(enabled.detail, /System settings can still silence/)
        assert.match(enabled.note, host === 'mac' ? /^Click/ : /^Tap/)
        assert.match(enabled.note, /review.*never approves/)
        assert.match(enabled.crewHint, /mute.*Crew/)
        for (const view of [enabled, consent]) {
            assert.match(view.privacy, /leave out message text/)
            if (host === 'mac') assert.doesNotMatch(view.privacy, /ongoing status/)
            else assert.match(view.privacy, /Where supported.*running or waiting/)
        }
        for (const state of [{ status: 'unconfigured' }, { ...off, available: false }, { status: 'signed-out' }]) {
            const view = notificationPreference(state, 'notifications', host)
            assert.equal(view.action, undefined)
            assert.equal(view.privacy, undefined)
            assert.equal(view.crewHint, undefined)
            assert.doesNotMatch(view.detail, /mobile app/)
        }
    }
})

test('native recovery identifies the right settings and retains revocation without promising delivery', () => {
    for (const [host, path] of [
        ['ios', /Settings.*Notifications.*DroverHand/],
        ['mac', /System Settings.*Notifications/],
        ['android', /Settings.*Apps.*DroverHand/],
    ]) {
        const denied = { ...off, permission: 'denied' }
        const blocked = notificationPreference(denied, 'enableNotifications', host)
        assert.match(blocked.detail, path)
        assert.equal(blocked.openSettings, host === 'ios' || host === 'mac')
        assert.equal(blocked.action, 'notifications')
        const revoked = notificationPreference(denied, 'disableNotifications', host)
        assert.equal(revoked.title, 'Off for this account')
        assert.equal(revoked.action, 'notifications')
        for (const permission of ['denied', 'undetermined', undefined]) {
            const saved = notificationPreference({ ...on, permission }, 'notifications', host)
            assert.equal(saved.action, 'disableNotifications')
            assert.equal(saved.recheck, true)
            assert.equal(saved.privacy, undefined)
            if (permission !== 'denied') assert.doesNotMatch(saved.title, /blocked/)
        }
    }
})

test('unconfirmed native changes require a read before another write', () => {
    for (const [state, action] of [
        [on, 'disableNotifications'],
        [off, 'enableNotifications'],
        [{ ...on, permission: 'denied', problem: 'Sample private failure' }, 'disableNotifications'],
    ]) {
        const view = notificationPreference(state, action, 'ios')
        assert.equal(view.error, true)
        assert.equal(view.action, 'notifications')
        assert.doesNotMatch(JSON.stringify(view), /Sample private/)
    }
})

test('iOS offers alerts once at sign-in and only reminds after a deferred first run', () => {
    assert.equal(notificationOffer(undefined, false), 'welcome')
    assert.equal(notificationOffer('later', false), undefined)
    assert.equal(notificationOffer('later', true), 'reminder')
    assert.equal(notificationOffer('dismissed', false), undefined)
    assert.equal(notificationOffer('dismissed', true), undefined)
})

test('iOS onboarding only offers permission for a known undecided account and settings after denial', () => {
    assert.equal(notificationInvitation(off, 'ios').action, 'enableNotifications')
    const blocked = notificationInvitation({ ...off, permission: 'denied' }, 'ios')
    assert.equal(blocked.openSettings, true)
    assert.equal(blocked.action, 'notifications')
    for (const state of [
        on, { ...off, permission: 'granted' }, { ...off, status: 'signed-out' },
        { ...off, status: 'unconfigured' }, { ...off, available: false },
        { ...off, permission: undefined }, { ...off, problem: 'unavailable' },
    ]) assert.equal(notificationInvitation(state, 'ios'), undefined)
})

test('Mac, Android and browser invitations use their own permission recovery', () => {
    for (const host of ['mac', 'android', 'web']) {
        assert.equal(notificationInvitation(off, host).action, 'enableNotifications')
        assert.equal(notificationInvitation(on, host), undefined)
        assert.equal(notificationInvitation({ ...off, available: false }, host), undefined)
        const blocked = notificationInvitation({ ...off, permission: 'denied' }, host)
        assert.equal(blocked.action, 'notifications')
        assert.equal(blocked.openSettings, host === 'mac')
        assert.match(blocked.detail, { mac: /System Settings/, android: /Apps/, web: /site settings/ }[host])
    }
    assert.equal(notificationInvitation({ ...off, permission: 'granted' }, 'android').action, 'enableNotifications')
    assert.equal(notificationInvitation(off, 'windows'), undefined)
})

test('Linux leaves the choice to the desktop, and never offers a button that does nothing', async () => {
    assert.equal(notificationHost('linux', false), 'linux')
    const shown = []
    const host = alertsWhileOpen((...notice) => shown.push(notice))
    const view = notificationPreference(await alertState(host, 'notifications'), undefined, 'linux')
    assert.match(view.title, /while DroverHand is open/)
    assert.equal(view.action, undefined)
    host.listen(() => {})()
    sendAlert(host, { title: 'Sample', body: 'Open the app', thread: 'c1' })
    assert.equal(shown.length, 1)
})

test('Windows says that alerts keep the app running, and recovers when the choice is not saved', () => {
    assert.equal(notificationHost('windows', false), 'windows')
    const view = (status, action) => notificationPreference({ status, problem: null }, action, 'windows')
    for (const action of [undefined, 'disableNotifications']) {
        const consent = view('off', action)
        assert.equal(consent.action, 'enableNotifications')
        assert.match(consent.note, /keeps running.*sign in to Windows/)
    }
    for (const action of [undefined, 'enableNotifications']) {
        const enabled = view('on', action)
        assert.equal(enabled.action, 'disableNotifications')
        assert.match(enabled.detail, /keeps running/)
        assert.match(enabled.privacy, /never shows/)
    }
    for (const failed of [view('off', 'enableNotifications'), view('on', 'disableNotifications'),
        notificationFailure('enableNotifications', new Error('Sample private failure'), 'windows')]) {
        assert.equal(failed.error, true)
        assert.equal(failed.action, 'notifications')
        assert.match(failed.detail, /Windows couldn’t save/)
    }
    assert.equal(view('signed-out').action, undefined)
})
