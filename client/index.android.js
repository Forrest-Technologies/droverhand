import { AppRegistry, NativeEventEmitter, NativeModules } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAndroidAttachmentFetch } from './src/androidAttachmentFetch'
import { androidCallVoice, createAndroidCallFetch } from './src/androidCall'
import { createAndroidCallHost } from './src/androidCallRuntime'
import { createAndroidCallConnect } from './src/androidCallSocket'
import { createAndroidFileOperations } from './src/androidFiles'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from './src/androidLiveEntry'
import {
    androidExpoProjectId,
    androidPushOptions,
    createAndroidExpoFetch,
    startAndroidPush,
} from './src/androidPush'
import { bindExpoNative } from './src/expoNativeRegistration'
import {
    androidFilesNative,
    androidHttpNative,
    androidLiveTransportEnabled,
    androidSocketNative,
    androidVoiceNative,
    createAndroidSecureStorage,
    pickAndroidFile,
} from './src/bridge.android'

// Debug stays on the labeled sample unless -Pdrover.liveTransport=true.
// Release always sets live transport and fails closed when the streaming
// adapter is missing. It does not fall back to the sample fixture.
const live = androidLiveTransportEnabled()
const http = live ? androidHttpNative() : undefined
const liveFetch = live ? createAndroidStreamingFetch(http) : undefined
const pushNative = NativeModules.DroverPush
const voiceModule = live ? androidVoiceNative() : undefined
const socketModule = live ? androidSocketNative() : undefined
if (live) {
    bindExpoNative(pushNative, { projectId: androidExpoProjectId(pushNative) })
}
const request = createAndroidEntryTransport({
    live,
    secureStorage: createAndroidSecureStorage(),
    pickFile: pickAndroidFile,
    fetch: liveFetch,
    attachmentFetch: live ? createAndroidAttachmentFetch(http) : undefined,
    files: live ? createAndroidFileOperations(androidFilesNative()) : undefined,
    push: live ? androidPushOptions(pushNative, createAndroidExpoFetch(http)) : undefined,
    call:
        live && liveFetch
            ? createAndroidCallHost({
                  voice: androidCallVoice(
                      voiceModule,
                      voiceModule ? new NativeEventEmitter(voiceModule) : undefined,
                  ),
                  available: Boolean(voiceModule && socketModule),
                  fetch: createAndroidCallFetch(liveFetch),
                  connect: createAndroidCallConnect(socketModule),
              })
            : undefined,
})
configureTransport(request)
if (live) {
    startAndroidPush(
        request,
        pushNative,
        pushNative ? new NativeEventEmitter(pushNative) : undefined,
    )
}

AppRegistry.registerComponent('Drover', () => App)
