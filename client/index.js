import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { pilotRequest } from './src/transport'

// Rollback entry for the managed gateway. Default iOS and Android bundles use
// index.apple.js and index.android.js. Keep this file until maintainers accept
// the replacement under ADR 0053.
configureTransport(pilotRequest)
AppRegistry.registerComponent('Drover', () => App)
