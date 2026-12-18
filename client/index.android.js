import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAndroidFixtureTransport } from './src/androidFixtureTransport'
import { createAndroidSecureStorage, pickAndroidFile } from './src/bridge.android'

// Isolated Android fixture transport while #1839 delivers the shared TypeScript HTTP client.
// Replacing this line with the #1839 transport connects the Android head to live servers.
configureTransport(
    createAndroidFixtureTransport({
        secureStorage: createAndroidSecureStorage(),
        pickFile: pickAndroidFile,
    }),
)

AppRegistry.registerComponent('Drover', () => App)
