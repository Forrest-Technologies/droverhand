import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from './src/androidLiveEntry'
import { androidHttpNative, androidLiveTransportEnabled, createAndroidSecureStorage, pickAndroidFile } from './src/bridge.android'

// Opt-in live entry. The default debug build keeps the labeled sample fixture.
// -Pdrover.liveTransport=true selects the shared HTTP client and fails closed
// when the streaming adapter is missing.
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
