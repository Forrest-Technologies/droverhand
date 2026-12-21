import { bytesToBase64 } from '../androidLiveEntry.ts'
import { createAvatarSync, type AvatarSyncClock } from './avatarSync.ts'
import type { AndroidVoiceNative } from './androidVoice.ts'
import type { AvatarPort, AvatarTiming } from './ports.ts'

export type AndroidAvatarPort = AvatarPort & {
    readonly face: 'still' | 'live' | 'stalled'
    dropPending(): void
    tick(): void
    close(): void
}

/**
 * Android face port. JPEG decode and display stay on the native `DroverLiveAvatar` view.
 * Reduced motion and a narrow layout are reported to the shared session, which
 * withholds live pictures when motion is reduced.
 */
export function createAndroidAvatar(
    native: AndroidVoiceNative,
    options: {
        reducedMotion: boolean
        narrow: boolean
        offersVideo: boolean
        policyAllowsAvatar: boolean
        playedMs: () => number
        clock?: AvatarSyncClock
    },
): AndroidAvatarPort {
    let face: AndroidAvatarPort['face'] = 'still'
    let closed = false
    const liveAllowed =
        options.offersVideo === true &&
        options.policyAllowsAvatar !== false &&
        options.reducedMotion !== true &&
        typeof native.showLive === 'function'
    const sync = createAvatarSync({
        playedMs: options.playedMs,
        clock: options.clock,
        present(jpeg) {
            if (closed || !liveAllowed) return false
            const shown = native.showLive?.(bytesToBase64(jpeg), null, null) === true
            face = shown ? 'live' : 'still'
            if (!shown) native.showStill?.()
            return shown
        },
    })
    const port: AndroidAvatarPort = {
        reducedMotion: options.reducedMotion === true,
        narrow: options.narrow === true,
        offersVideo: liveAllowed,
        policyAllowsAvatar: options.policyAllowsAvatar === true,
        get face() {
            return face
        },
        showStill() {
            sync.clear()
            face = 'still'
            native.showStill?.()
        },
        showLive(jpeg: Uint8Array, timing: AvatarTiming) {
            if (closed) return
            if (!liveAllowed || jpeg.byteLength === 0) {
                sync.clear()
                face = 'still'
                native.showStill?.()
                return
            }
            if (!sync.offer(jpeg, timing)) {
                face = 'still'
                native.showStill?.()
            }
        },
        showStalled() {
            sync.clear()
            face = 'stalled'
            native.showStalled?.()
        },
        dropPending() {
            sync.dropPending()
        },
        tick() {
            sync.tick()
        },
        close() {
            if (closed) return
            closed = true
            sync.close()
            face = 'still'
            native.showStill?.()
        },
    }
    return port
}
