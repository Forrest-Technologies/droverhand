import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAndroidAttachmentFetch } from './src/androidAttachmentFetch'
import { createAndroidFileOperations } from './src/androidFiles'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from './src/androidLiveEntry'
import {
    androidFilesNative,
    androidHttpNative,
    androidLiveTransportEnabled,
    createAndroidSecureStorage,
    pickAndroidFile,
} from './src/bridge.android'

// Debug stays on the labeled sample unless -Pdrover.liveTransport=true.
// Release always sets live transport and fails closed when the streaming
// adapter is missing. It does not fall back to the sample fixture.
const live = androidLiveTransportEnabled()
configureTransport(
    createAndroidEntryTransport({
        live,
        secureStorage: createAndroidSecureStorage(),
        pickFile: pickAndroidFile,
        fetch: live ? createAndroidStreamingFetch(androidHttpNative()) : undefined,
        attachmentFetch: live ? createAndroidAttachmentFetch(androidHttpNative()) : undefined,
        files: live ? createAndroidFileOperations(androidFilesNative()) : undefined,
    }),
)

AppRegistry.registerComponent('Drover', () => App)
