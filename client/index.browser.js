import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createBrowserEntryTransport } from './src/browserLiveEntry'

// Same-origin cookies, antiforgery, and fetch. This entry does not load the
// managed gateway and does not fall back to a sample fixture.
configureTransport(createBrowserEntryTransport())

AppRegistry.registerComponent('Drover', () => App)

// A browser host has to mount into a page root. Registration alone draws nothing.
const page = globalThis.document
if (page) {
    const root = page.getElementById('root')
    if (!root) throw new Error('The browser page is missing its root.')
    AppRegistry.runApplication('Drover', { rootTag: root })
}
