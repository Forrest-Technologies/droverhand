import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAppleEntryTransport } from './src/appleLiveEntry'
import { createAppleSecureStorage } from './src/bridge.apple'
import { appleFetch } from './src/appleFetch'

// Live shared HTTP only. Missing #1851 appleFetch fails closed; this host does
// not register a sample fixture or React Native's default fetch.
configureTransport(
    createAppleEntryTransport({
        secureStorage: createAppleSecureStorage(),
        fetch: appleFetch,
    }),
)

AppRegistry.registerComponent('Drover', () => App)
