import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const root = resolve(import.meta.dirname, '..')

test('Apple development identity stays distinct from the release identifier', () => {
    const plist = readFileSync(resolve(root, 'apple/Info.plist'), 'utf8')
    assert.match(plist, /<string>ai\.droverhand\.client\.dev<\/string>/)
    assert.doesNotMatch(plist, /<string>ai\.droverhand\.client<\/string>/)
    assert.doesNotMatch(plist, /com\.forresttechnologies\.drover\.client/)
})

test('Apple build includes sibling Networking and Media modules when those files exist', () => {
    const build = readFileSync(resolve(root, 'apple/tools/build.sh'), 'utf8')
    assert.match(build, /Networking\/\*\.mm/)
    assert.match(build, /Media\/\*\.mm/)
    assert.match(build, /Push\/\*\.mm/)
    const bundle = readFileSync(resolve(root, 'bundle.cjs'), 'utf8')
    assert.doesNotMatch(bundle, /appleFetchAbsent/)
    const entry = readFileSync(resolve(root, 'index.apple.js'), 'utf8')
    assert.match(entry, /createApiTransport|createAppleEntryTransport/)
    assert.match(entry, /bindAppleHttp.*NativeModules.DroverHttp/)
    assert.match(entry, /bindAppleSocket.*NativeModules.DroverSocket/)
    assert.match(entry, /attachmentFetch: appleAttachmentFetch/)
    assert.match(entry, /applePushOptions/)
    assert.match(entry, /startApplePush/)
    assert.doesNotMatch(entry, /pilotRequest/)
    assert.doesNotMatch(entry, /createAppleCall/)
    assert.doesNotMatch(entry, /enableNotifications/)
    const hostSource = readFileSync(resolve(root, 'apple/Host.mm'), 'utf8')
    assert.match(hostSource, /DroverPushInstallNotificationDelegate/)
    assert.match(hostSource, /DroverPushDidReceive/)
    assert.doesNotMatch(hostSource, /requestAuthorization/)
    assert.doesNotMatch(hostSource, /openURL/)
})

test('production Apple registration stays on the pilot entry', () => {
    const index = readFileSync(resolve(root, 'index.js'), 'utf8')
    assert.match(index, /pilotRequest/)
})

test('simulator development builds carry Keychain entitlements without a profile', () => {
    const entitlements = readFileSync(resolve(root, 'apple/Simulator.entitlements'), 'utf8')
    assert.match(entitlements, /<string>ai\.droverhand\.client\.dev<\/string>/)
    assert.match(entitlements, /keychain-access-groups/)
    assert.doesNotMatch(entitlements, /ai\.droverhand\.client</)
    const build = readFileSync(resolve(root, 'apple/tools/build.sh'), 'utf8')
    assert.match(build, /iossimulator-arm64/)
    assert.match(build, /codesign --force --sign -/)
    assert.match(build, /Simulator\.entitlements/)
    assert.match(build, /-sectcreate,__TEXT,__entitlements,/)
    assert.match(build, /-sectcreate,__TEXT,__ents_der,/)
    assert.doesNotMatch(build, /--entitlements\s/)
    assert.doesNotMatch(build, /CODE_SIGN_IDENTITY|PROVISIONING_PROFILE|Apple Development|iPhone Developer/)
    const verify = readFileSync(resolve(root, 'apple/tools/verify-payload.py'), 'utf8')
    assert.match(verify, /Signature=adhoc/)
    assert.match(verify, /embedded.mobileprovision/)
    assert.match(verify, /must stay unsigned/)
    assert.match(verify, /must not carry simulator Keychain entitlements/)
})

test('Keychain reports availability before the first secret write', () => {
    const keychain = readFileSync(resolve(root, 'apple/Keychain.mm'), 'utf8')
    assert.match(keychain, /Probe\(\)/)
    assert.match(keychain, /errSecMissingEntitlement/)
    assert.match(keychain, /sessionOnly = YES/)
    assert.match(keychain, /WriteProbeItem/)
    assert.match(keychain, /errSecInteractionNotAllowed/)
    const readme = readFileSync(resolve(root, 'apple/README.md'), 'utf8')
    assert.match(readme, /sessionOnly/)
    assert.match(readme, /ad-hoc/)
    const bridge = readFileSync(resolve(root, 'src/bridge.apple.ts'), 'utf8')
    assert.match(bridge, /available: false, sessionOnly: true/)
    assert.doesNotMatch(bridge, /if \(!native.secureStatus\) return \{ available: true, sessionOnly: false \}/)
})
