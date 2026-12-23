import { acceptAvatarJpeg } from './call/jpeg.ts'
import { base64ToBytes, type AppleMediaNative } from './call/appleMedia.ts'

type Face = Pick<AppleMediaNative, 'showStill' | 'showStalled' | 'showLive'>

/** The native module carries sound. The live face is an ordinary image, so its calls end here. */
export function windowsMedia<T extends Omit<AppleMediaNative, keyof Face | 'subscribe'>>(sound: T, show: (jpegBase64: string | null) => void) {
    return {
        snapshot: () => sound.snapshot(),
        playedMs: () => sound.playedMs(),
        enqueue: (pcm: string) => sound.enqueue(pcm),
        flush: () => sound.flush(),
        closeSpeaker: () => sound.closeSpeaker(),
        closeMicrophone: () => sound.closeMicrophone(),
        requestMicrophone: () => sound.requestMicrophone(),
        openSpeaker: () => sound.openSpeaker(),
        openMicrophone: () => sound.openMicrophone(),
        decodeSpeech: (audio: string, contentType: string) => sound.decodeSpeech!(audio, contentType),
        showStill: () => show(null),
        showStalled: () => show(null),
        showLive(jpeg: string) {
            const accepted = !!acceptAvatarJpeg(base64ToBytes(jpeg))
            if (accepted) show(jpeg)
            return accepted
        },
    }
}
