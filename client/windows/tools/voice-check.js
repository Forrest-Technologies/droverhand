// The entry point of the voice check. It is the whole app, except that a stand-in takes the place
// of the microphone and the speaker, which the test computers do not have. No release holds it.
import { NativeEventEmitter, TurboModuleRegistry } from 'react-native'

const events = new NativeEventEmitter()
const find = TurboModuleRegistry.getEnforcing
const bytesPerMs = 48
const frameMs = 20
// 20 ms of a constant, almost silent signal.
const quiet = 'AQAB'.repeat((frameMs * bytesPerMs) / 3)

function standIn(real) {
    let queued = 0
    let played = 0
    let since = 0
    let speaking = false
    let microphone
    const advance = () => {
        const now = Date.now()
        if (speaking) played = Math.min(queued, played + now - since)
        since = now
        return played
    }
    return {
        snapshot: () => ({
            ...real.snapshot(), availability: 'ok', cancelsEcho: true, playedMs: advance(),
            speakerOpen: speaking, microphoneOpen: !!microphone,
        }),
        playedMs: advance,
        enqueue(pcm) {
            advance()
            queued += (pcm.length * 3) / 4 / bytesPerMs
        },
        flush() {
            queued = advance()
        },
        async openSpeaker() {
            advance()
            speaking = true
        },
        closeSpeaker() {
            queued = advance()
            speaking = false
        },
        requestMicrophone: async () => 'ok',
        async openMicrophone() {
            microphone ??= setInterval(() => events.emit('droverMediaCapture', quiet), frameMs)
            return 'ok'
        },
        closeMicrophone() {
            clearInterval(microphone)
            microphone = undefined
        },
        decodeSpeech: (audio, contentType) => real.decodeSpeech(audio, contentType),
    }
}

TurboModuleRegistry.getEnforcing = (name) => (name === 'DroverMedia' ? standIn(find(name)) : find(name))
require('../../index.windows')
