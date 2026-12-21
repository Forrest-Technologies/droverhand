import { startHistory } from './src/browserHistory'
import { AppRegistry } from 'react-native'
import App from './src/App'
import { configureTransport } from './src/client'
import { createBrowserFileOperations } from './src/browserFiles'
import { createBrowserEntryTransport } from './src/browserLiveEntry'

// Same-origin cookies, antiforgery, fetch, and the page file picker. This entry
// does not load the managed gateway and does not fall back to a sample fixture.
configureTransport(
    createBrowserEntryTransport({
        files: createBrowserFileOperations(),
    }),
)

AppRegistry.registerComponent('Drover', () => App)

// The server consumed the code in the separate sign-in tab. The editor verifies
// the result with its own session, even if this notification is forged.
const returned = new URLSearchParams(globalThis.location?.search)
if (returned.has('tool-sign-in')) {
    const connection = returned.get('connection')
    globalThis.history.replaceState(null, '', globalThis.location.pathname)
    if (connection && globalThis.BroadcastChannel) {
        const channel = new BroadcastChannel('tool-sign-in:' + connection)
        channel.postMessage('check')
        channel.close()
        globalThis.close()
    }
}

// A browser host has to mount into a page root. Registration alone draws nothing.
const page = globalThis.document
if (page) {
    startHistory(globalThis)
    const root = page.getElementById('root')
    if (!root) throw new Error('The browser page is missing its root.')
    AppRegistry.runApplication('Drover', { rootTag: root })
}
