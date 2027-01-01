import { AppRegistry, NativeEventEmitter, NativeModules } from 'react-native'
import { createAndroidRecorder } from './src/nativeRecorder'
import { createAndroidSpeechPlayback } from './src/nativeSpeechPlayback'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAndroidAttachmentFetch } from './src/androidAttachmentFetch'
import { androidCallVoice, createAndroidCallFetch } from './src/androidCall'
import { createAndroidCallHost } from './src/androidCallRuntime'
import { createAndroidCallConnect } from './src/androidCallSocket'
import { createAndroidSharing } from './src/androidSharing'
import { createAndroidFileOperations } from './src/androidFiles'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from './src/androidLiveEntry'
import {
    androidExpoProjectId,
    androidPushOptions,
    createAndroidExpoFetch,
    startAndroidPush,
} from './src/androidPush'
import { bindExpoNative } from './src/expoNativeRegistration'
import { createAndroidUnifiedPushHost, startAndroidUnifiedPush } from './src/androidUnifiedPush'
import {
    androidFilesNative,
    androidHttpNative,
    androidLiveTransportEnabled,
    androidSocketNative,
    androidVoiceNative,
    createAndroidSecureStorage,
    pickAndroidFile,
    takeAndroidPaste,
} from './src/bridge.android'

// Debug stays on the labeled sample unless -Pdrover.liveTransport=true.
// Release always sets live transport and fails closed when the streaming
// adapter is missing. It does not fall back to the sample fixture.
const live = androidLiveTransportEnabled()
const http = live ? androidHttpNative() : undefined
const liveFetch = live ? createAndroidStreamingFetch(http) : undefined
const pushNative = NativeModules.DroverPush
const unifiedPushNative = NativeModules.DroverUnifiedPush
const voiceModule = live ? androidVoiceNative() : undefined
const socketModule = live ? androidSocketNative() : undefined
if (live) {
    bindExpoNative(pushNative, { projectId: androidExpoProjectId(pushNative) })
}
const voice = androidCallVoice(voiceModule, voiceModule ? new NativeEventEmitter(voiceModule) : undefined)
const files = live ? androidFilesNative() : undefined
const request = createAndroidEntryTransport({
    live,
    speech: voiceModule ? (session) => ({
        platform: 'device',
        recorder: (maxBytes) => createAndroidRecorder(session, voice, { maxBytes }),
        playback: createAndroidSpeechPlayback(session, voice),
    }) : undefined,
    secureStorage: createAndroidSecureStorage(),
    pickFile: pickAndroidFile,
    takePaste: takeAndroidPaste,
    fetch: liveFetch,
    attachmentFetch: live ? createAndroidAttachmentFetch(http) : undefined,
    files: live ? createAndroidFileOperations(androidFilesNative()) : undefined,
    sharing: files && NativeModules.Drover?.takeShare
        ? createAndroidSharing(NativeModules.Drover, files, new NativeEventEmitter(NativeModules.Drover))
        : undefined,
    runStatus: NativeModules.DroverRunStatus ?? null,
    push: live ? androidPushOptions(pushNative, createAndroidExpoFetch(http)) : undefined,
    unifiedPush: live ? createAndroidUnifiedPushHost(unifiedPushNative) : undefined,
    call:
        live && liveFetch
            ? createAndroidCallHost({
                  voice,
                  available: Boolean(voiceModule && socketModule),
                  fetch: createAndroidCallFetch(liveFetch),
                  connect: createAndroidCallConnect(socketModule),
              })
            : undefined,
    socket: socketModule,
    terminalNative: socketModule ?? null,
})
configureTransport(request)
if (live) {
    startAndroidPush(
        request,
        pushNative,
        pushNative ? new NativeEventEmitter(pushNative) : undefined,
    )
    startAndroidUnifiedPush(
        request,
        unifiedPushNative,
        unifiedPushNative ? new NativeEventEmitter(unifiedPushNative) : undefined,
    )
}

AppRegistry.registerComponent('Drover', () => App)
