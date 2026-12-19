import { createAppleFileOperations } from './src/appleFiles'
import { AppRegistry, NativeModules } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAppleEntryTransport } from './src/appleLiveEntry'
import { createAppleSecureStorage } from './src/bridge.apple'
import { appleAttachmentFetch } from './src/appleAttachmentFetch'
import { appleFetch, bindAppleHttp } from './src/appleFetch'
import { bindAppleSocket } from './src/appleCallSocket'
import { appleExpoProjectId, applePushOptions, startApplePush } from './src/applePush'
import { bindExpoNative } from './src/expoNativeRegistration'

bindAppleHttp(NativeModules.DroverHttp)
bindAppleSocket(NativeModules.DroverSocket)
bindExpoNative(NativeModules.DroverPush, { projectId: appleExpoProjectId(NativeModules.DroverPush) })
const request = createAppleEntryTransport({
    secureStorage: createAppleSecureStorage(),
    fetch: appleFetch,
    attachmentFetch: appleAttachmentFetch,
    files: createAppleFileOperations(NativeModules.DroverFiles),
    push: applePushOptions(NativeModules.DroverPush),
})
configureTransport(request)
startApplePush(request, NativeModules.DroverPush)

AppRegistry.registerComponent('Drover', () => App)
