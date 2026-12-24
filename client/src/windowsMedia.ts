import { acceptAvatarJpeg, readJpegSize } from './call/jpeg.ts'
import { base64ToBytes, type AppleMediaNative } from './call/appleMedia.ts'

type Face = Pick<AppleMediaNative, 'showStill' | 'showStalled' | 'showLive'>

/** The native module carries sound. The live face is an ordinary image, so its calls end here. */
export function windowsMedia<T extends Omit<AppleMediaNative, keyof Face | 'subscribe'>>(sound: T, show: (jpegBase64: string | null, size?: string) => void) {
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
            const bytes = base64ToBytes(jpeg)
            const size = acceptAvatarJpeg(bytes) && readJpegSize(bytes)
            if (size) show(jpeg, size.width + 'x' + size.height)
            return !!size
        },
    }
}
