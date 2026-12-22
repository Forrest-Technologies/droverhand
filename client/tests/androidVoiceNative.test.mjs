import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// Pins the Kotlin/JS contract for Android live voice (#1848) so a rename, launch-time
// permission regression, or accidental avatar claim fails offline under Node tests.
const root = resolve(import.meta.dirname, '..')
const native = resolve(root, 'android/app/src/main/java/com/forresttechnologies/drover/react')
const readNative = (name) => readFileSync(resolve(native, name), 'utf8').replace(/\r\n/g, '\n')
const readSrc = (name) => readFileSync(resolve(root, 'src', name), 'utf8').replace(/\r\n/g, '\n')

const voiceModule = readNative('DroverVoiceModule.kt')
const socketModule = readNative('DroverSocketModule.kt')
const pkg = readNative('DroverPackage.kt')
const manifest = readFileSync(resolve(root, 'android/app/src/main/AndroidManifest.xml'), 'utf8')
const entry = readFileSync(resolve(root, 'index.android.js'), 'utf8')
const bridge = readSrc('bridge.android.ts')

test('DroverPackage registers DroverSocket and DroverVoice', () => {
    assert.match(socketModule, /const val NAME = "DroverSocket"/)
    assert.match(voiceModule, /const val NAME = "DroverVoice"/)
    assert.match(pkg, /DroverSocketModule\.NAME -> DroverSocketModule\(reactContext\)/)
    assert.match(pkg, /DroverVoiceModule\.NAME -> DroverVoiceModule\(reactContext\)/)
    assert.match(bridge, /NativeModules\.DroverSocket/)
    assert.match(bridge, /NativeModules\.DroverVoice/)
})

test('DroverSocket and DroverVoice export every method and event JS binds', () => {
    for (const method of ['open', 'send', 'receive', 'close']) {
        assert.match(socketModule, new RegExp(`@ReactMethod\\s+fun ${method}\\(`), `DroverSocket.${method}`)
    }
    for (const method of [
        'snapshot',
        'requestMicrophone',
        'openSpeaker',
        'decodeSpeech',
        'enqueue',
        'flush',
        'closeSpeaker',
        'openMicrophone',
        'closeMicrophone',
    ]) {
        assert.match(voiceModule, new RegExp(`@ReactMethod\\s+fun ${method}\\(`), `DroverVoice.${method}`)
    }
    // React Native rejects the entire module at startup if a synchronous method returns void.
    for (const method of ['showStill', 'showStalled', 'showLive']) {
        assert.match(
            voiceModule,
            new RegExp(`@ReactMethod\\(isBlockingSynchronousMethod = true\\)\\s+fun ${method}\\([^)]*\\): Boolean`),
            `DroverVoice.${method} must return a synchronous Boolean`,
        )
    }
    const voiceTs = readSrc('call/androidVoice.ts')
    for (const [constant, eventName] of [
        ['CAPTURE_EVENT', 'droverVoiceCapture'],
        ['PLAYED_EVENT', 'droverVoicePlayed'],
        ['INTERRUPTION_EVENT', 'droverVoiceInterruption'],
    ]) {
        assert.match(voiceModule, new RegExp(`${constant} = "${eventName}"`))
        assert.match(voiceTs, new RegExp(`'${eventName}'`))
    }
})

test('only DroverVoiceModule.requestMicrophone asks for RECORD_AUDIO permission', () => {
    assert.match(manifest, /android\.permission\.RECORD_AUDIO/)
    assert.match(manifest, /android\.permission\.MODIFY_AUDIO_SETTINGS/)
    const asks = [...voiceModule.matchAll(/requestPermissions\(/g)]
    assert.equal(asks.length, 1)
    const method = voiceModule.slice(
        voiceModule.indexOf('fun requestMicrophone('),
        voiceModule.indexOf('fun openSpeaker('),
    )
    assert.match(method, /Manifest\.permission\.RECORD_AUDIO/)
    assert.match(method, /requestPermissions\(/)
    for (const file of ['MainActivity.kt', 'DroverApplication.kt', 'AndroidVoiceEngine.kt', 'AndroidPlatformAudio.kt']) {
        assert.doesNotMatch(readNative(file), /requestPermissions\(/, file)
    }
    assert.doesNotMatch(entry, /requestMicrophone/)
})

test('Android live entry wires live voice and the DroverLiveAvatar decoder', () => {
    assert.match(entry, /createAndroidCallHost/)
    assert.match(entry, /androidCallVoice/)
    assert.match(entry, /createAndroidCallConnect/)
    assert.match(entry, /createAndroidCallFetch/)
    assert.doesNotMatch(entry, /DroverAvatarView/)
    for (const file of [
        'androidCall.ts',
        'androidCallRuntime.ts',
        'androidCallSocket.ts',
        'call/androidPorts.ts',
        'call/androidVoice.ts',
        'call/androidAvatar.ts',
    ]) {
        assert.doesNotMatch(readSrc(file), /DroverAvatarView/, file)
    }
    assert.match(voiceModule, /fun showLive\(/)
    assert.match(voiceModule, /fun showStill\(/)
    assert.match(voiceModule, /fun showStalled\(/)
    assert.match(pkg, /DroverLiveAvatarManager/)
    assert.match(readNative('DroverLiveAvatarManager.kt'), /const val NAME = "DroverLiveAvatar"/)
    assert.doesNotMatch(voiceModule, /DroverAvatarView|droverMediaAvatar/)
})
