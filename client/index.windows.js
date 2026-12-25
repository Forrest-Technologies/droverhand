import { installAbort, installTextDecoder } from './src/windowsRuntime'
import { AppRegistry, AppState, Dimensions, NativeEventEmitter } from 'react-native'
import App from './src/App'
import portraits from './assets/characters.json'
import { configureTransport } from './src/client'
import { createAppleEntryTransport } from './src/appleLiveEntry'
import { createWindowsSecureStorage } from './src/bridge.windows'
import { bindAppAlerts } from './src/appAlerts'
import { appleAttachmentFetch } from './src/appleAttachmentFetch'
import { appleFetch, bindAppleHttp } from './src/appleFetch'
import { appleCallMedia } from './src/appleCall'
import { createAppleCallHost } from './src/appleCallRuntime'
import { bindDesktopSharing } from './src/desktopSharing'
import { bindAppleSocket } from './src/appleCallSocket'
import { createAppleSharing } from './src/appleSharing'
import { createAppleRecorder } from './src/nativeRecorder'
import { createAppleSpeechPlayback } from './src/nativeSpeechPlayback'
import { showWindowsAvatar } from './src/windowsAvatar'
import { createWindowsFileOperations } from './src/windowsFiles'
import { windowsMedia } from './src/windowsMedia'
import { windowsModule } from './src/windowsNative'

// The Windows modules in client/windows/app implement the same contracts as the Apple ones.
installAbort()
installTextDecoder()
const events = new NativeEventEmitter()
// React Native for Windows reads the size of the window once, in pixels, and with its borders.
const resize = (size) => Dimensions.set({ windowPhysicalPixels: size, screenPhysicalPixels: size })
events.addListener('droverWindow', resize)
const host = windowsModule('Drover')
resize(host.windowSize())
// It also never says that the window was closed or minimized, or that animations were turned off.
const report = (state) => events.emit('appStateDidChange', { app_state: state })
events.addListener('droverState', report)
events.addListener('droverMotion', (reduced) => events.emit('REDUCE_MOTION_EVENT', reduced))
// React Native listens for the state once AppState has loaded.
if (AppState.isAvailable) report(host.windowState())
const socket = windowsModule('DroverSocket')
const sharing = windowsModule('DroverSharing')
bindAppleHttp(windowsModule('DroverHttp'))
bindAppleSocket(socket)
let alertsChanged = () => {}
bindAppAlerts({
    show(title, body, chat, portrait) {
        const png = portraits[portrait]?.Rest.split(',')[1] ?? ''
        host.notify(title, body, false, chat, png)
    },
    on: () => host.runsInBackground(),
    async turn(on) {
        await host.runInBackground(on)
        alertsChanged()
    },
    listen(open) {
        const sub = events.addListener('droverNotice', open)
        return () => sub.remove()
    },
})
const helper = windowsModule('DroverDesktop')
bindDesktopSharing({
    open: () => helper.open(),
    send: (command) => helper.send(command),
    pickFolder: () => windowsModule('DroverFiles').pickFolder(),
    listen: (receive) => events.addListener('droverDesktop', receive),
    notify: (title, body) => host.notify(title, body, true, '', ''),
})
const media = appleCallMedia(windowsMedia(windowsModule('DroverMedia'), showWindowsAvatar), events)
configureTransport(createAppleEntryTransport({
    secureStorage: createWindowsSecureStorage(),
    fetch: appleFetch,
    attachmentFetch: appleAttachmentFetch,
    files: createWindowsFileOperations(windowsModule('DroverFiles')),
    sharing: createAppleSharing(sharing, sharing, events),
    runStatus: windowsModule('DroverRunStatus'),
    ownAlerts: { on: () => host.runsInBackground(), changes: (listener) => { alertsChanged = listener } },
    speech: (session) => ({
        platform: 'device',
        recorder: (maxBytes) => createAppleRecorder(session, media, { maxBytes }),
        playback: createAppleSpeechPlayback(session, media),
    }),
    call: createAppleCallHost({ media }),
    terminalNative: socket,
}))

AppRegistry.registerComponent('Drover', () => App)
