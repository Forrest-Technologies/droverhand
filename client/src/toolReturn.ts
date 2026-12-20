import { Linking } from 'react-native'
import { toolTicket } from './toolConnections'

export function listenForToolReturn(_connection: string, receive: (ticket?: string) => void) {
    const subscription = Linking.addEventListener('url', ({ url }) => {
        const ticket = toolTicket(url)
        if (ticket) receive(ticket)
    })
    return () => subscription.remove()
}

export async function openToolSignIn(url: string): Promise<string | undefined> {
    await Linking.openURL(url)
    return undefined
}
