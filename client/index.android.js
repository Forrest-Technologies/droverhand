import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from './src/androidLiveEntry'
import { androidHttpNative, androidLiveTransportEnabled, createAndroidSecureStorage, pickAndroidFile } from './src/bridge.android'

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
    }),
)

AppRegistry.registerComponent('Drover', () => App)
