// The browser finishes sign-in and the open editor re-reads the result from the server.
export function listenForToolReturn(_connection: string, _receive: (ticket?: string) => void) {
    return () => {}
}

export { openExternal as openToolSignIn } from './bridge'
