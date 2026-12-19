import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createBrowserEntryTransport } from './src/browserLiveEntry'

// Same-origin cookies, antiforgery, and fetch. This entry does not load the
// managed gateway and does not fall back to a sample fixture.
configureTransport(createBrowserEntryTransport())

AppRegistry.registerComponent('Drover', () => App)
