import { Linking, NativeEventEmitter } from 'react-native'
import { toolTicket } from './toolConnections'
import { windowsModule } from './windowsNative'

const native = windowsModule<{ takeLink(): string }>('Drover')
const events = new NativeEventEmitter()

/** The browser returns through the app's link type. The link waits in the host until an editor takes it. */
export function listenForToolReturn(_connection: string, receive: (ticket?: string) => void) {
    const take = () => {
        const ticket = toolTicket(native.takeLink())
        if (ticket) receive(ticket)
    }
    const link = events.addListener('droverLink', take)
    take()
    return () => link.remove()
}

export async function openToolSignIn(url: string): Promise<string | undefined> {
    await Linking.openURL(url)
    return undefined
}
