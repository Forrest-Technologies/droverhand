import { installAbort, installTextDecoder } from './src/windowsRuntime'
import { AppRegistry, NativeModules } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAppleEntryTransport } from './src/appleLiveEntry'
import { createWindowsSecureStorage } from './src/bridge.windows'
import { appleAttachmentFetch } from './src/appleAttachmentFetch'
import { appleFetch, bindAppleHttp } from './src/appleFetch'
import { bindAppleSocket } from './src/appleCallSocket'
import { createAppleFileOperations } from './src/appleFiles'

// The Windows modules in client/windows/app implement the same contracts as the Apple ones.
installAbort()
installTextDecoder()
bindAppleHttp(NativeModules.DroverHttp)
bindAppleSocket(NativeModules.DroverSocket)
configureTransport(createAppleEntryTransport({
    secureStorage: createWindowsSecureStorage(),
    fetch: appleFetch,
    attachmentFetch: appleAttachmentFetch,
    files: createAppleFileOperations(NativeModules.DroverFiles),
    terminalNative: NativeModules.DroverSocket ?? null,
}))

AppRegistry.registerComponent('Drover', () => App)
