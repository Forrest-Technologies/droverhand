import { createAppleFileOperations } from './src/appleFiles'
import { createAppleSharing } from './src/appleSharing'
import { AppRegistry, NativeEventEmitter, NativeModules } from 'react-native'
import { createAppleRecorder } from './src/nativeRecorder'
import { createAppleSpeechPlayback } from './src/nativeSpeechPlayback'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAppleEntryTransport } from './src/appleLiveEntry'
import { createAppleSecureStorage } from './src/bridge.apple'
import { appleAttachmentFetch } from './src/appleAttachmentFetch'
import { appleFetch, bindAppleHttp } from './src/appleFetch'
import { appleCallMedia } from './src/appleCall'
import { createAppleCallHost } from './src/appleCallRuntime'
import { bindAppleSocket } from './src/appleCallSocket'
import { appleExpoProjectId, applePushOptions, startApplePush } from './src/applePush'
import { bindExpoNative } from './src/expoNativeRegistration'
import { bindDesktopSharing } from './src/desktopSharing'

bindAppleHttp(NativeModules.DroverHttp)
bindAppleSocket(NativeModules.DroverSocket)
bindExpoNative(NativeModules.DroverPush, { projectId: appleExpoProjectId(NativeModules.DroverPush) })
// Only the Mac app has this module.
const helper = NativeModules.DroverDesktop
if (helper) {
    const events = new NativeEventEmitter(helper)
    bindDesktopSharing({
        open: () => helper.open(),
        send: (command) => helper.send(command),
        pickFolder: () => helper.pickFolder(),
        listen: (receive) => events.addListener('droverDesktop', receive),
        notify: (title, body) => helper.notify(title, body),
    })
}
const mediaModule = NativeModules.DroverMedia
const media = appleCallMedia(mediaModule, mediaModule ? new NativeEventEmitter(mediaModule) : undefined)
const request = createAppleEntryTransport({
    speech: mediaModule ? (session) => ({
        platform: 'device',
        recorder: (maxBytes) => createAppleRecorder(session, media, { maxBytes }),
        playback: createAppleSpeechPlayback(session, media),
    }) : undefined,
    secureStorage: createAppleSecureStorage(),
    fetch: appleFetch,
    attachmentFetch: appleAttachmentFetch,
    files: createAppleFileOperations(NativeModules.DroverFiles),
    sharing: NativeModules.DroverSharing?.takeShare
        ? createAppleSharing(
            NativeModules.DroverSharing,
            NativeModules.DroverSharing,
            new NativeEventEmitter(NativeModules.DroverSharing),
        )
        : undefined,
    runStatus: NativeModules.DroverRunStatus ?? null,
    push: applePushOptions(NativeModules.DroverPush),
    call: createAppleCallHost({
        media,
        available: Boolean(mediaModule),
    }),
    terminalNative: NativeModules.DroverSocket ?? null,
})
configureTransport(request)
if (NativeModules.DroverPush) {
    startApplePush(request, NativeModules.DroverPush, new NativeEventEmitter(NativeModules.DroverPush))
}

AppRegistry.registerComponent('Drover', () => App)
