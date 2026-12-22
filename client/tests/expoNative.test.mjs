import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import {
    bindExpoNative,
    expoNativeConfigured,
    expoPushTokenUrl,
    readExpoNativeStatus,
} from '../src/expoNative.ts'
import {
    exchangeExpoPushToken,
    registerExpoNative,
    registerExpoNativeDevice,
    requestExpoNativePermission,
} from '../src/expoNativeRegistration.ts'

const root = resolve(import.meta.dirname, '..')
const projectId = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'

function host(overrides = {}) {
    const state = {
        available: true,
        permission: 'undetermined',
        applicationId: 'ai.droverhand.client.dev',
        deviceId: 'ABC-DEF',
        development: true,
        apsEnvironment: 'development',
        deviceToken: '',
        prompts: 0,
        registers: 0,
        ...overrides,
    }
    return {
        state,
        async status() {
            return { ...state }
        },
        async requestPermission() {
            state.prompts += 1
            state.permission = 'granted'
            return { permission: 'granted', granted: true }
        },
        async registerRemote() {
            state.registers += 1
            if (state.permission !== 'granted') throw new Error('native register refused')
            state.deviceToken = '0a1bff'
            return {
                type: 'ios',
                deviceToken: state.deviceToken,
                applicationId: state.applicationId,
                deviceId: state.deviceId,
                development: state.development,
            }
        },
    }
}

test('unconfigured Expo push stays disabled and never prompts', async () => {
    const native = host()
    bindExpoNative(native, { projectId: '' })
    const status = await readExpoNativeStatus()
    assert.equal(status.configured, false)
    assert.equal(status.available, false)
    assert.match(status.reason, /not configured/)
    await assert.rejects(() => requestExpoNativePermission(), /not configured/)
    await assert.rejects(() => registerExpoNativeDevice(), /not configured/)
    await assert.rejects(() => registerExpoNative(), /not configured/)
    assert.equal(native.state.prompts, 0)
    assert.equal(native.state.registers, 0)
    bindExpoNative(undefined)
})

test('status never asks for permission', async () => {
    const native = host()
    bindExpoNative(native, { projectId })
    const status = await readExpoNativeStatus()
    assert.equal(status.configured, true)
    assert.equal(status.permission, 'undetermined')
    assert.equal(native.state.prompts, 0)
    bindExpoNative(undefined)
})

test('a granted prompt wins over a stale undetermined status', async () => {
    const native = host()
    native.status = async () => ({ ...native.state, permission: 'undetermined' })
    native.requestPermission = async () => ({ permission: 'granted', granted: true })
    bindExpoNative(native, { projectId })
    const granted = await requestExpoNativePermission()
    assert.equal(granted.permission, 'granted')
    bindExpoNative(undefined)
})

test('permission is requested only through the explicit hook', async () => {
    const native = host()
    bindExpoNative(native, { projectId })
    await assert.rejects(() => registerExpoNativeDevice(), /Allow notifications/)
    assert.equal(native.state.prompts, 0)
    const granted = await requestExpoNativePermission()
    assert.equal(granted.permission, 'granted')
    assert.equal(native.state.prompts, 1)
    bindExpoNative(undefined)
})

test('registration stays unavailable without a push entitlement', async () => {
    const native = host({ available: false, reason: 'Push is not available on this development host.' })
    bindExpoNative(native, { projectId })
    const status = await readExpoNativeStatus()
    assert.equal(status.available, false)
    await assert.rejects(() => requestExpoNativePermission(), /not available/)
    assert.equal(native.state.prompts, 0)
    bindExpoNative(undefined)
})

test('Expo token exchange uses the documented endpoint and body', async () => {
    const seen = []
    const token = await exchangeExpoPushToken(
        {
            type: 'ios',
            data: '0a1bff',
            applicationId: 'ai.droverhand.client.dev',
            deviceId: 'ABC-DEF',
            development: true,
        },
        { projectId },
        async (url, init) => {
            seen.push({ url, init })
            return {
                ok: true,
                status: 200,
                async json() {
                    return { data: { expoPushToken: 'ExponentPushToken[sample-token]' } }
                },
            }
        },
    )
    assert.equal(token.data, 'ExponentPushToken[sample-token]')
    assert.equal(seen.length, 1)
    assert.equal(seen[0].url, expoPushTokenUrl)
    assert.equal(seen[0].url, 'https://exp.host/--/api/v2/push/getExpoPushToken')
    assert.deepEqual(JSON.parse(seen[0].init.body), {
        type: 'apns',
        deviceId: 'abc-def',
        development: true,
        appId: 'ai.droverhand.client.dev',
        deviceToken: '0a1bff',
        projectId,
    })
})

test('registerExpoNative exchanges only after permission and device registration', async () => {
    const native = host({ permission: 'granted' })
    bindExpoNative(native, { projectId })
    const token = await registerExpoNative(native, { projectId }, async () => ({
        ok: true,
        status: 200,
        async json() {
            return { data: { expoPushToken: 'ExpoPushToken[sample-token]' } }
        },
    }))
    assert.equal(token.type, 'expo')
    assert.equal(native.state.registers, 1)
    assert.equal(native.state.prompts, 0)
    bindExpoNative(undefined)
})

test('malformed project ids stay unconfigured', () => {
    assert.equal(expoNativeConfigured({ projectId: 'live-secret' }), false)
    assert.equal(expoNativeConfigured({ projectId }), true)
})

test('Apple host compiles Push modules and keeps development signing unchanged', () => {
    const build = readFileSync(resolve(root, 'apple/tools/build.sh'), 'utf8')
    assert.match(build, /Push\/\*\.mm/)
    assert.match(build, /UserNotifications/)
    assert.doesNotMatch(build, /CODE_SIGN_IDENTITY|PROVISIONING_PROFILE|Apple Development|iPhone Developer/)
    const entitlements = readFileSync(resolve(root, 'apple/Simulator.entitlements'), 'utf8')
    assert.doesNotMatch(entitlements, /aps-environment/)
    const hostSource = readFileSync(resolve(root, 'apple/Host.mm'), 'utf8')
    assert.match(hostSource, /DroverPushDidRegister/)
    assert.doesNotMatch(hostSource, /requestAuthorization/)
    assert.doesNotMatch(hostSource, /registerForRemoteNotifications/)
    const entry = readFileSync(resolve(root, 'index.apple.js'), 'utf8')
    assert.match(entry, /bindExpoNative/)
    assert.match(entry, /applePushOptions/)
    assert.match(entry, /startApplePush/)
    assert.match(entry, /appleExpoProjectId/)
    assert.doesNotMatch(entry, /requestExpoNativePermission/)
    assert.doesNotMatch(entry, /registerExpoNative/)
    assert.doesNotMatch(entry, /enableNotifications/)
    const push = readFileSync(resolve(root, 'apple/Push/DroverPush.mm'), 'utf8')
    assert.match(push, /requestAuthorizationWithOptions/)
    const module = readFileSync(resolve(root, 'apple/Push/DroverPushModule.mm'), 'utf8')
    assert.match(module, /RCT_EXPORT_METHOD\(createInstallationId:/)
    assert.match(module, /RCT_EXPORT_METHOD\(openNotificationSettings:/)
    assert.match(module, /UIApplicationOpenNotificationSettingsURLString/)
    assert.match(module, /RCT_EXPORT_MODULE\(DroverPush\)/)
})

test('Apple permission recovery only continues when Settings grants access', async () => {
    const native = host({ permission: 'denied' })
    let opened = 0
    native.openNotificationSettings = async () => { opened++ }
    const config = { projectId }
    assert.equal((await requestExpoNativePermission(native, config)).permission, 'denied')
    await assert.rejects(registerExpoNativeDevice(native, config), /off for DroverHand/)
    assert.equal(native.state.registers, 0)
    native.openNotificationSettings = async () => {
        native.state.permission = 'granted'
        throw new Error('deadline')
    }
    assert.equal((await requestExpoNativePermission(native, config)).permission, 'denied')
    assert.equal((await requestExpoNativePermission(native, config)).permission, 'granted')
    assert.equal(opened, 1)
    assert.equal(native.state.prompts, 0)
})

test('Apple token, Expo network and Expo response failures are distinct and redact diagnostics', async () => {
    const native = host({ permission: 'granted' })
    const config = { projectId }
    const fail = async () => { throw new Error('private provider response') }
    await assert.rejects(registerExpoNative(native, config, fail), { message: 'Could not reach Expo for notifications.' })
    await assert.rejects(registerExpoNative(native, config, async () => ({ ok: true, json: fail })),
        { message: 'Expo did not issue a notification token.' })
    native.registerRemote = fail
    await assert.rejects(registerExpoNative(native, config, fail),
        { message: 'This device could not register for notifications.' })
})
