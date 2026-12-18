import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { pilotRequest } from './src/transport'

configureTransport(pilotRequest)
AppRegistry.registerComponent('Drover', () => App)
