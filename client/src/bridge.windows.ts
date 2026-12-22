import { Linking, NativeEventEmitter, NativeModules } from 'react-native'
import type { AppleSecureStorage } from './appleLiveEntry'

/** Methods of the `Drover` module in client/windows/app. Every Windows build ships all of them. */
type NativeDroverWindows = {
    copyText(text: string): Promise<void>
    setLightTheme(light: boolean): void
    secureStatus(): Promise<{ available: boolean; sessionOnly: boolean }>
    secureGet(key: string): Promise<string | null>
    secureSet(key: string, value: string): Promise<void>
    secureRemove(key: string): Promise<void>
    secureClearPrefix(prefix: string): Promise<void>
    addListener(eventName: string): void
    removeListeners(count: number): void
}

const native = NativeModules.Drover as NativeDroverWindows
const events = new NativeEventEmitter(native)

/** Files dropped on the window or pasted into the composer arrive as native tickets. */
export function composerTransfers(receive: (ticket?: number, problem?: string) => void) {
    const sub = events.addListener('droverTransfer', (value) => {
        const { ticket, problem } = (value ?? {}) as { ticket?: unknown; problem?: unknown }
        if (typeof problem === 'string') receive(undefined, problem)
        else if (typeof ticket === 'number') receive(ticket)
    })
    return () => sub.remove()
}

export async function copyText(text: string): Promise<void> {
    await native.copyText(text)
}

// The composer handles Return through its own key events on Windows.
export function composerReturn(_send: (text: string) => void) {
    return () => {}
}

export async function openExternal(address: string) {
    if (!/^https?:\/\//.test(address)) throw new Error('Unsupported link.')
    await Linking.openURL(address)
}

export function guardBrowserExit() {
    return undefined
}

export function revealComposerCaret() {}

export function useBackAction(_enabled: boolean, _onBack: () => void) {}

/** The title bar follows the app's theme, which may differ from the Windows setting. */
export function syncSystemBars(light: boolean) {
    native.setLightTheme(light)
}

export function createWindowsSecureStorage(): AppleSecureStorage {
    return {
        status: () => native.secureStatus(),
        get: (key) => native.secureGet(key),
        set: (key, value) => native.secureSet(key, value),
        remove: (key) => native.secureRemove(key),
        clearPrefix: (prefix) => native.secureClearPrefix(prefix),
    }
}
