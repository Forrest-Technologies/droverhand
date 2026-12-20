import { createAppleAvatar, type AppleAvatarPort } from './appleAvatar.ts'
import { readAvailability, type AppleMediaNative } from './appleMedia.ts'
import { createAppleMicrophone, type AppleMicrophonePort } from './appleMicrophone.ts'
import { createAppleSpeaker, type AppleSpeakerPort } from './appleSpeaker.ts'
import { holdAudioForCall } from './audioHold.ts'

export type AppleCallPorts = {
    microphone: AppleMicrophonePort
    speaker: AppleSpeakerPort
    avatar: AppleAvatarPort
    close(): void
}

/**
 * Builds the three host ports for one Apple call.
 * Ask for the microphone here. The shared session still opens capture only after `ready`.
 */
export async function createAppleCallPorts(
    native: AppleMediaNative,
    options: {
        offersVideo: boolean
        policyAllowsAvatar: boolean
        requestPermission?: boolean
    },
): Promise<AppleCallPorts> {
    // Ends any dictation first: this call's ports close the shared microphone as they go.
    const release = await holdAudioForCall()
    let snapshot
    try {
        if (options.requestPermission !== false) {
            await native.requestMicrophone()
        }
        snapshot = native.snapshot()
    } catch (error) {
        release()
        throw error
    }
    const microphone = createAppleMicrophone(native, readAvailability(snapshot.availability))
    const speaker = createAppleSpeaker(native, snapshot.cancelsEcho !== false)
    const avatar = createAppleAvatar(native, {
        reducedMotion: snapshot.reducedMotion === true,
        narrow: snapshot.narrow === true,
        offersVideo: options.offersVideo === true,
        policyAllowsAvatar: options.policyAllowsAvatar !== false,
    })
    let closed = false
    return {
        microphone,
        speaker,
        avatar,
        close() {
            // Once only: a second native close could reach a later recording.
            if (closed) return
            closed = true
            microphone.close()
            speaker.close()
            avatar.showStill()
            release()
        },
    }
}

export { bindAppleMediaNative, bytesToBase64, base64ToBytes } from './appleMedia.ts'
export type { AppleMediaNative, AppleMediaSnapshot } from './appleMedia.ts'
export type { AppleAvatarPort } from './appleAvatar.ts'
export type { AppleMicrophonePort } from './appleMicrophone.ts'
export type { AppleSpeakerPort } from './appleSpeaker.ts'
