import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const root = resolve(import.meta.dirname, '..')
const native = resolve(root, 'android/app/src/main/java/com/forresttechnologies/drover/react')
const read = (name) => readFileSync(resolve(native, name), 'utf8').replace(/\r\n/g, '\n')
const module = read('DroverUnifiedPushModule.kt')
const engine = read('UnifiedPushEngine.kt')
const receiver = read('UnifiedPushReceiver.kt')
const application = read('DroverApplication.kt')
const manifest = readFileSync(resolve(root, 'android/app/src/main/AndroidManifest.xml'), 'utf8')
const entry = readFileSync(resolve(root, 'index.android.js'), 'utf8')

test('the native UnifiedPush module is separate from Expo DroverPush', () => {
    assert.match(module, /const val NAME = "DroverUnifiedPush"/)
    assert.match(entry, /NativeModules\.DroverUnifiedPush/)
    assert.match(entry, /NativeModules\.DroverPush/)
    assert.match(read('DroverPushModule.kt'), /const val NAME = "DroverPush"/)
})

test('launch binds the store and never registers a distributor', () => {
    assert.match(application, /UnifiedPushEngine\.of\(this, secureStorage\)/)
    assert.doesNotMatch(application, /\.register\(/)
    assert.doesNotMatch(application, /requestPermissions\(/)
    assert.match(engine, /Launch never calls \[register\]/)
})

test('the receiver is exported and the connector actions are declared', () => {
    assert.match(manifest, /android:name="\.UnifiedPushReceiver"/)
    assert.match(manifest, /android:exported="true"/)
    assert.match(manifest, /org.unifiedpush.android.distributor.REGISTER/)
    assert.match(receiver, /sentFromPackage/)
    assert.doesNotMatch(receiver, /Log\.|println\(|privateKey|authSecret/)
})

test('registration returns device keys only to the shared client host', () => {
    for (const method of ['distributors', 'status', 'requestPermission', 'register', 'subscription', 'unregister']) {
        assert.match(module, new RegExp(`fun ${method}\\(`), method)
    }
    const status = module.slice(module.indexOf('fun status('), module.indexOf('fun requestPermission('))
    assert.doesNotMatch(status, /publicKey|authSecret|privateKey/)
})
