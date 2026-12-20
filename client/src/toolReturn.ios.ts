import { NativeModules } from 'react-native'
import { toolTicket } from './toolConnections'

export function listenForToolReturn() {
    // The system authentication session delivers its own return.
    return () => {}
}

export async function openToolSignIn(url: string): Promise<string> {
    const callback: string = await NativeModules.DroverToolSignIn.begin(url)
    const ticket = toolTicket(callback)
    if (!ticket) throw new Error('Sign-in didn’t finish.')
    return ticket
}
