import { createAppleFileOperations } from './src/appleFiles'
import { AppRegistry, NativeEventEmitter, NativeModules } from 'react-native'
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

bindAppleHttp(NativeModules.DroverHttp)
bindAppleSocket(NativeModules.DroverSocket)
bindExpoNative(NativeModules.DroverPush, { projectId: appleExpoProjectId(NativeModules.DroverPush) })
const mediaModule = NativeModules.DroverMedia
const request = createAppleEntryTransport({
    secureStorage: createAppleSecureStorage(),
    fetch: appleFetch,
    attachmentFetch: appleAttachmentFetch,
    files: createAppleFileOperations(NativeModules.DroverFiles),
    push: applePushOptions(NativeModules.DroverPush),
    call: createAppleCallHost({
        media: appleCallMedia(mediaModule, mediaModule ? new NativeEventEmitter(mediaModule) : undefined),
        available: Boolean(mediaModule),
    }),
})
configureTransport(request)
startApplePush(request, NativeModules.DroverPush)

AppRegistry.registerComponent('Drover', () => App)
