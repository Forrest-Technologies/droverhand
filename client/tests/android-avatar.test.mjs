import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'
import { bindAndroidVoiceNative, createAndroidAvatar, createAndroidCallPorts } from '../src/call/index.ts'
import { bytesToBase64 } from '../src/androidLiveEntry.ts'

const jpeg = new Uint8Array(readFileSync(resolve(import.meta.dirname, 'fixtures/avatar-8x6.jpg')))

function fakeNative(initial = {}) {
    const state = {
        reducedMotion: false,
        narrow: true,
        faces: [],
        lastJpeg: null,
        decodeOk: true,
        playedMs: 0,
        ...initial,
    }
    return {
        state,
        async snapshot() {
            return {
                availability: 'ok',
                cancelsEcho: true,
                reducedMotion: state.reducedMotion,
                narrow: state.narrow,
                playedMs: state.playedMs,
                speakerOpen: false,
                microphoneOpen: false,
            }
        },
        playedMs() {
            return state.playedMs
        },
        enqueue() {},
        flush() {},
        closeSpeaker() {},
        closeMicrophone() {},
        async requestMicrophone() {
            return 'ok'
        },
        async openSpeaker() {},
        async openMicrophone() {
            return 'ok'
        },
        showStill() {
            state.faces.push('still')
        },
        showStalled() {
            state.faces.push('stalled')
        },
        showLive(jpegBase64) {
            if (state.decodeOk === false || !jpegBase64) return false
            state.faces.push('live')
            state.lastJpeg = jpegBase64
            return true
        },
    }
}

test('reduced motion withholds the Android live face', async () => {
    const native = fakeNative({ reducedMotion: true })
    const ports = await createAndroidCallPorts(native, {
        requestPermission: false,
        offersVideo: true,
        policyAllowsAvatar: true,
    })
    assert.equal(ports.avatar.reducedMotion, true)
    assert.equal(ports.avatar.offersVideo, false)
    ports.avatar.showLive(jpeg, { answer: 1, audioMs: 20 })
    assert.equal(ports.avatar.face, 'still')
    assert.equal(native.state.lastJpeg, null)
    ports.close()
})

test('a decoded JPEG is handed to the native display store', async () => {
    const native = fakeNative()
    const ports = await createAndroidCallPorts(native, {
        requestPermission: false,
        offersVideo: true,
        policyAllowsAvatar: true,
    })
    ports.avatar.showLive(jpeg, { answer: 2, audioMs: null })
    assert.equal(ports.avatar.face, 'live')
    assert.equal(native.state.lastJpeg, bytesToBase64(jpeg))
    native.state.decodeOk = false
    ports.avatar.showLive(jpeg, { answer: 2, audioMs: null })
    assert.equal(ports.avatar.face, 'still')
    ports.avatar.showStalled()
    assert.equal(ports.avatar.face, 'stalled')
    ports.close()
    ports.close()
})

test('bindAndroidVoiceNative exposes avatar methods only when the module provides them', () => {
    const without = bindAndroidVoiceNative({
        snapshot: async () => ({ availability: 'ok' }),
        requestMicrophone: async () => 'ok',
        openSpeaker: async () => {},
        openMicrophone: async () => 'ok',
    })
    assert.equal(typeof without.showLive, 'undefined')
    const native = fakeNative()
    const bound = bindAndroidVoiceNative(native)
    assert.equal(typeof bound.showLive, 'function')
    assert.equal(bound.showLive(bytesToBase64(jpeg), 1, 40), true)
})

test('createAndroidAvatar ignores a late picture after close', () => {
    const native = fakeNative()
    const avatar = createAndroidAvatar(native, {
        reducedMotion: false,
        narrow: true,
        offersVideo: true,
        policyAllowsAvatar: true,
        playedMs: () => 0,
    })
    avatar.showLive(jpeg, { answer: 1, audioMs: null })
    avatar.close()
    native.state.faces.length = 0
    avatar.showLive(jpeg, { answer: 1, audioMs: null })
    assert.deepEqual(native.state.faces, [])
})
