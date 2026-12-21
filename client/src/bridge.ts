import { NativeEventEmitter, NativeModules, Linking } from 'react-native'
const native = NativeModules.Drover
const events = new NativeEventEmitter(native)
// The native picker supplies attachments. Browser drops and paste are scoped to its own text field.
export function composerTransfers(_receive: (ticket?: number, problem?: string) => void, _field?: unknown) {
    return () => {}
}
export async function copyText(text: string): Promise<void> {
    await native.copyText(text)
}

export function composerReturn(send: (text: string) => void) {
    const sub = events.addListener('composerReturn', (value) => {
        if (typeof value === 'string') send(value)
    })
    return () => sub.remove()
}

export async function openExternal(address: string) {
    if (!/^https?:\/\//.test(address)) throw new Error('Unsupported link.')
    await Linking.openURL(address)
}

// The app keeps its own view stack. Only browser documents have an unload event.
export function guardBrowserExit() {
    return undefined
}

export function revealComposerCaret() {
    native.revealComposerCaret()
}

export function useBackAction(_enabled: boolean, _onBack: () => void) {}

export function syncSystemBars(_light: boolean) {}
