import { bytesToBase64, type AppleMediaNative } from './appleMedia.ts'
import type { AvatarPort, AvatarTiming } from './ports.ts'

export type AppleAvatarPort = AvatarPort & {
    face: 'still' | 'live' | 'stalled'
}

/**
 * Apple face port. JPEG decode and display stay on the native view.
 * Reduced motion and a narrow layout are reported to the shared session, which
 * withholds live pictures when motion is reduced.
 */
export function createAppleAvatar(
    native: AppleMediaNative,
    options: {
        reducedMotion: boolean
        narrow: boolean
        offersVideo: boolean
        policyAllowsAvatar: boolean
    },
): AppleAvatarPort {
    let face: AppleAvatarPort['face'] = 'still'
    const liveAllowed =
        options.offersVideo === true && options.policyAllowsAvatar !== false && options.reducedMotion !== true
    const port: AppleAvatarPort = {
        reducedMotion: options.reducedMotion === true,
        narrow: options.narrow === true,
        offersVideo: liveAllowed,
        policyAllowsAvatar: options.policyAllowsAvatar !== false,
        get face() {
            return face
        },
        showStill() {
            face = 'still'
            native.showStill()
        },
        showLive(jpeg: Uint8Array, timing: AvatarTiming) {
            if (!liveAllowed || jpeg.byteLength === 0) {
                face = 'still'
                native.showStill()
                return
            }
            const shown = native.showLive(bytesToBase64(jpeg), timing.answer, timing.audioMs)
            face = shown ? 'live' : 'still'
            if (!shown) native.showStill()
        },
        showStalled() {
            face = 'stalled'
            native.showStalled()
        },
    }
    return port
}
