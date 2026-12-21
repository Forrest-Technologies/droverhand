import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'
import {
    acceptAvatarJpeg,
    createAvatarSync,
    createBrowserAvatar,
    createBrowserCallPorts,
    readJpegSize,
    subscribeBrowserAvatar,
} from '../src/call/index.ts'

const jpeg = new Uint8Array(readFileSync(resolve(import.meta.dirname, 'fixtures/avatar-8x6.jpg')))

function fakeClock() {
    let now = 0
    const timers = []
    return {
        now: () => now,
        every(milliseconds, tick) {
            const item = { milliseconds, tick }
            timers.push(item)
            return () => {
                const index = timers.indexOf(item)
                if (index >= 0) timers.splice(index, 1)
            }
        },
        advance(ms) {
            now += ms
            for (const item of [...timers]) item.tick()
        },
        get pending() {
            return timers.length
        },
    }
}

test('the synthetic fixture is an 8×6 JPEG the host may show', () => {
    assert.deepEqual(readJpegSize(jpeg), { width: 8, height: 6 })
    assert.ok(acceptAvatarJpeg(jpeg))
    assert.equal(acceptAvatarJpeg(Uint8Array.from([0xff, 0xd8, 0xff, 0xd9])), null)
    assert.equal(readJpegSize(Uint8Array.from([0x00, 0x01, 0x02])), null)
})

test('subscribeBrowserAvatar replays the current JPEG and clears on stall, still, and close', () => {
    const avatar = createBrowserAvatar({
        offersVideo: true,
        policyAllowsAvatar: true,
        reducedMotion: false,
        playedMs: () => 0,
    })
    avatar.showLive(jpeg, { answer: 1, audioMs: null })
    const seen = []
    const stop = subscribeBrowserAvatar((frame) => seen.push(frame ? frame.byteLength : null))
    assert.equal(seen[0], jpeg.byteLength)
    avatar.showStalled()
    assert.equal(seen.at(-1), null)
    avatar.showLive(jpeg, { answer: 1, audioMs: null })
    const remount = []
    const stopRemount = subscribeBrowserAvatar((frame) => remount.push(frame ? frame.byteLength : null))
    assert.equal(remount[0], jpeg.byteLength)
    avatar.showStill()
    assert.equal(remount.at(-1), null)
    avatar.showLive(jpeg, { answer: 1, audioMs: null })
    avatar.close()
    const afterClose = []
    const stopAfter = subscribeBrowserAvatar((frame) => afterClose.push(frame))
    assert.equal(afterClose[0], null)
    stop()
    stopRemount()
    stopAfter()
})

test('a later call isolates stale pictures from the previous generation', () => {
    const first = createBrowserAvatar({
        offersVideo: true,
        policyAllowsAvatar: true,
        playedMs: () => 0,
    })
    first.showLive(jpeg, { answer: 1, audioMs: null })
    const second = createBrowserAvatar({
        offersVideo: true,
        policyAllowsAvatar: true,
        playedMs: () => 0,
    })
    const seen = []
    const stop = subscribeBrowserAvatar((frame) => seen.push(frame ? frame.byteLength : null))
    assert.equal(seen[0], null)
    first.showLive(jpeg, { answer: 1, audioMs: null })
    first.close()
    assert.equal(seen.at(-1), null)
    second.showLive(jpeg, { answer: 2, audioMs: null })
    assert.equal(seen.at(-1), jpeg.byteLength)
    stop()
    second.close()
})

test('reduced motion and a withheld policy never publish a live JPEG', () => {
    const reduced = createBrowserAvatar({
        offersVideo: true,
        policyAllowsAvatar: true,
        reducedMotion: true,
        playedMs: () => 0,
    })
    const seen = []
    const stop = subscribeBrowserAvatar((frame) => seen.push(frame))
    reduced.showLive(jpeg, { answer: 1, audioMs: null })
    assert.equal(reduced.offersVideo, false)
    assert.equal(reduced.face, 'still')
    assert.equal(seen.at(-1), null)
    reduced.close()
    stop()
})

test('pictures with a speech position wait for played audio, stay bounded, and recover when playback stalls', () => {
    let played = 0
    const shown = []
    const clock = fakeClock()
    const sync = createAvatarSync({
        playedMs: () => played,
        present(frame) {
            shown.push(frame.byteLength)
            return true
        },
        clock,
    })
    assert.equal(sync.offer(jpeg, { answer: 1, audioMs: 80 }), true)
    assert.equal(shown.length, 0)
    played = 40
    clock.advance(20)
    assert.equal(shown.length, 0)
    played = 80
    clock.advance(20)
    assert.equal(shown.length, 1)

    shown.length = 0
    played = 80
    for (const audioMs of [100, 120, 140, 160]) {
        sync.offer(jpeg, { answer: 1, audioMs })
    }
    played = 200
    clock.advance(20)
    assert.equal(shown.length, 1)

    shown.length = 0
    played = 200
    sync.offer(jpeg, { answer: 1, audioMs: 1400 })
    assert.equal(shown.length, 1)

    shown.length = 0
    played = 200
    sync.offer(jpeg, { answer: 1, audioMs: 400 })
    assert.equal(shown.length, 0)
    clock.advance(250)
    assert.equal(shown.length, 1)
    sync.close()
})

test('createBrowserCallPorts offers a face only when the host authorizes one', () => {
    const withheld = createBrowserCallPorts({
        getUserMedia: async () => ({ getTracks: () => [] }),
        createAudioContext: () => {
            throw new Error('ports must not open audio here')
        },
        reducedMotion: false,
        narrow: true,
    })
    assert.equal(withheld.avatar.offersVideo, false)
    withheld.close()

    const allowed = createBrowserCallPorts({
        getUserMedia: async () => ({ getTracks: () => [] }),
        createAudioContext: () => {
            throw new Error('ports must not open audio here')
        },
        reducedMotion: false,
        narrow: true,
        offersVideo: true,
        policyAllowsAvatar: true,
    })
    assert.equal(allowed.avatar.offersVideo, true)
    assert.equal(allowed.avatar.narrow, true)
    allowed.avatar.showLive(jpeg, { answer: 1, audioMs: null })
    assert.equal(allowed.avatar.face, 'live')
    allowed.speaker.flush()
    allowed.close()
})
