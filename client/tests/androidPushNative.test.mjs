import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// The Kotlin module cannot run under node. These checks pin the names the shared
// JavaScript (src/androidPush.ts, src/expoNative*.ts) reads, so a rename on either
// side fails here instead of on a device.
const root = resolve(import.meta.dirname, '..')
const native = resolve(root, 'android/app/src/main/java/com/forresttechnologies/drover/react')
const read = (name) => readFileSync(resolve(native, name), 'utf8').replace(/\r\n/g, '\n')
const module = read('DroverPushModule.kt')
const service = read('DroverMessagingService.kt')
const manifest = readFileSync(resolve(root, 'android/app/src/main/AndroidManifest.xml'), 'utf8')
const entry = readFileSync(resolve(root, 'index.android.js'), 'utf8')

test('the native module is named DroverPush and exports the project id constant', () => {
    assert.match(module, /const val NAME = "DroverPush"/)
    assert.match(entry, /NativeModules\.DroverPush/)
    assert.match(module, /mapOf\("projectId" to /)
})

test('the native module has every method the shared client calls', () => {
    for (const method of ['status', 'createInstallationId', 'requestPermission', 'registerRemote', 'pendingWake', 'clearPendingWake']) {
        assert.match(module, new RegExp(`@ReactMethod\\s+fun ${method}\\(promise: Promise\\)`), method)
    }
})

test('registration returns the fields the token exchange reads', () => {
    for (const field of ['type', 'deviceToken', 'applicationId', 'deviceId', 'development']) {
        assert.match(module, new RegExp(`put\\w+\\("${field}"`), field)
    }
    assert.match(module, /putString\("type", "android"\)/)
})

test('events use the names startAndroidPush listens for, and a wake carries only a kind', () => {
    const js = readFileSync(resolve(root, 'src/androidPush.ts'), 'utf8')
    assert.match(module, /WAKE_EVENT = "droverPushWake"/)
    assert.match(module, /ROTATED_EVENT = "droverPushRotated"/)
    assert.match(js, /'droverPushWake'/)
    assert.match(js, /'droverPushRotated'/)
    const wake = module.slice(module.indexOf('override fun deliverWake'), module.indexOf('override fun deliverRotated'))
    assert.equal((wake.match(/put\w+\(/g) ?? []).length, 1)
    assert.match(wake, /putString\(PushWake\.KIND, kind\)/)
})

test('only requestPermission asks for notification permission', () => {
    const asks = [...module.matchAll(/requestPermissions\(/g)]
    assert.equal(asks.length, 1)
    const method = module.slice(module.indexOf('fun requestPermission('), module.indexOf('fun registerRemote('))
    assert.match(method, /requestPermissions\(/)
    for (const file of ['MainActivity.kt', 'DroverApplication.kt', 'DroverMessagingService.kt', 'PushFirebase.kt']) {
        assert.doesNotMatch(read(file), /requestPermissions\(/, file)
    }
})

test('launch never starts a token request and the service keeps only the wake kind', () => {
    const application = read('DroverApplication.kt')
    assert.doesNotMatch(application, /fetchToken|\.token\b|registerRemote/)
    assert.match(manifest, /firebase_messaging_auto_init_enabled"\s+android:value="false"/)
    assert.match(service, /PushWake\.kindOf\(message\.data\) \?: return/)
    assert.doesNotMatch(service, /getString\("(url|threadId|link)"|data\["(url|threadId|link)"\]/)
})

test('both Android delivery paths stay quiet while the activity is resumed', () => {
    const activity = read('MainActivity.kt')
    assert.match(activity, /override fun onResume\(\) \{[^}]*inForeground = true/)
    assert.match(activity, /override fun onPause\(\) \{[^}]*inForeground = false/)
    for (const code of [service, read('UnifiedPushReceiver.kt')]) {
        assert.match(code, /if \(MainActivity\.inForeground\) return[\s\S]*manager\.notify\(/)
    }
    assert.match(service, /showWake\(message, kind\)\s+PushWakeHub.shared.received\(kind\)/)
})
