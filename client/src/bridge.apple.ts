import { Linking, NativeEventEmitter, NativeModules } from 'react-native'
import type { AppleSecureStorage, AppleSecureStorageStatus } from './appleLiveEntry'

type NativeDroverApple = {
    copyText?: (text: string) => Promise<void>
    revealComposerCaret?: () => void
    setSystemBarStyle?: (light: boolean) => void
    secureStatus?: () => Promise<AppleSecureStorageStatus>
    secureGet?: (key: string) => Promise<string | null>
    secureSet?: (key: string, value: string) => Promise<void>
    secureRemove?: (key: string) => Promise<void>
    secureClearPrefix?: (prefix: string) => Promise<void>
    addListener?: (eventName: string) => void
    removeListeners?: (count: number) => void
}

const native = (NativeModules.Drover ?? undefined) as NativeDroverApple | undefined
const events = native ? new NativeEventEmitter(native as never) : undefined

const files = NativeModules.DroverFiles
const transfers = files?.setPasteSession ? new NativeEventEmitter(files) : undefined
let pasteSession = 0

export function composerTransfers(receive: (ticket?: number, problem?: string) => void) {
    if (!transfers) return () => {}
    const session = ++pasteSession
    const sub = transfers.addListener('composerPaste', value => {
        const event = value as { session: number; ticket?: number; problem?: string }
        if (event.session === session) receive(event.ticket, event.problem)
    })
    files.setPasteSession(session)
    return () => {
        sub.remove()
        if (session === pasteSession) files.setPasteSession(0)
    }
}

export async function copyText(text: string): Promise<void> {
    if (!native?.copyText) throw new Error('Clipboard is unavailable on this device.')
    await native.copyText(text)
}

export function composerReturn(send: (text: string) => void) {
    if (!events) return () => {}
    const sub = events.addListener('composerReturn', (value) => {
        if (typeof value === 'string') send(value)
    })
    return () => sub.remove()
}

export async function openExternal(address: string) {
    if (!/^https?:\/\//.test(address)) throw new Error('Unsupported link.')
    await Linking.openURL(address)
}

export function guardBrowserExit() {
    return undefined
}

export function revealComposerCaret() {
    native?.revealComposerCaret?.()
}

export function useBackAction(_enabled: boolean, _onBack: () => void) {}

export function syncSystemBars(light: boolean) {
    native?.setSystemBarStyle?.(light)
}

function createMemoryFallbackStorage(): AppleSecureStorage {
    const store = new Map<string, string>()
    return {
        async status() {
            return { available: false, sessionOnly: true }
        },
        async get(key) {
            return store.get(key) ?? null
        },
        async set(key, value) {
            store.set(key, value)
        },
        async remove(key) {
            store.delete(key)
        },
        async clearPrefix(prefix) {
            for (const key of Array.from(store.keys())) {
                if (key.startsWith(prefix)) store.delete(key)
            }
        },
    }
}

export function createAppleSecureStorage(): AppleSecureStorage {
    if (!native?.secureGet || !native?.secureSet || !native?.secureRemove || !native?.secureClearPrefix) {
        return createMemoryFallbackStorage()
    }
    return {
        async status() {
            if (!native.secureStatus) return { available: false, sessionOnly: true }
            return native.secureStatus()
        },
        get: (key) => native.secureGet!(key),
        set: (key, value) => native.secureSet!(key, value),
        remove: (key) => native.secureRemove!(key),
        clearPrefix: (prefix) => native.secureClearPrefix!(prefix),
    }
}
