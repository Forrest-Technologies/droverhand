import { AppRegistry, NativeEventEmitter } from 'react-native'
import './src/linuxText'
import App from './src/App'
import { configureTransport } from './src/client'
import { createAppleEntryTransport } from './src/appleLiveEntry'
import { createWindowsSecureStorage } from './src/bridge.windows'
import { alertsWhileOpen, bindAppAlerts } from './src/appAlerts'
import { appleAttachmentFetch } from './src/appleAttachmentFetch'
import { appleFetch, bindAppleHttp } from './src/appleFetch'
import { bindDesktopSharing } from './src/desktopSharing'
import { createWindowsFileOperations } from './src/windowsFiles'
import { windowsModule } from './src/windowsNative'

// The modules in client/linux/native implement the same contracts as the Windows ones.
// Voice, calls, the share sheet and run status are not in this app yet, so the client leaves them out.
const events = new NativeEventEmitter()
bindAppleHttp(windowsModule('DroverHttp'))
const notify = (urgent) => (title, body) => windowsModule('Drover').notify(title, body, urgent)
bindAppAlerts(alertsWhileOpen(notify(false)))
const helper = windowsModule('DroverDesktop')
bindDesktopSharing({
    open: () => helper.open(),
    send: (command) => helper.send(command),
    pickFolder: () => windowsModule('DroverFiles').pickFolder(),
    listen: (receive) => events.addListener('droverDesktop', receive),
    notify: notify(true),
})
configureTransport(createAppleEntryTransport({
    secureStorage: createWindowsSecureStorage(),
    fetch: appleFetch,
    attachmentFetch: appleAttachmentFetch,
    files: createWindowsFileOperations(windowsModule('DroverFiles')),
    terminalNative: windowsModule('DroverSocket'),
}))

AppRegistry.registerComponent('Drover', () => App)
