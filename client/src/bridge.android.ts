import { useEffect, useRef } from 'react'
import { BackHandler, findNodeHandle, Linking, NativeEventEmitter, NativeModules } from 'react-native'
import { createBackStack } from './androidBackStack'
import { createComposerTransfers, type ComposerPasteEvents } from './androidComposerPaste'
import type { AndroidSocketNative } from './androidCallSocket'
import type { AndroidStreamingNative } from './androidLiveEntry'
import type { AndroidVoiceNativeModule } from './call/androidVoice'

export type SecureStorageStatus = {
    available: boolean
    sessionOnly: boolean
}

export type SecureStorageBinding = {
    status: () => Promise<SecureStorageStatus>
    get: (key: string) => Promise<string | null>
    set: (key: string, value: string) => Promise<void>
    remove: (key: string) => Promise<void>
    clearPrefix: (prefix: string) => Promise<void>
}

export type PickedAndroidFile = {
    id: string
    name: string
    size: number
    contentType: string
    kind: string
    width?: number
    height?: number
    /** Small picture of a pasted image, made by the host. Never part of a saved draft. */
    thumbnail?: string
    previewDataUri?: string
    previewText?: string
    previewCut?: boolean
    problem?: string
}

export type PickFileRequest = {
    mimeTypes: string[]
    maxBytes?: number
    purpose: 'attachment' | 'portrait' | 'project'
}

export type WindowFoldMetrics = {
    widthDp: number
    heightDp: number
    sizeClass: 'compact' | 'medium' | 'expanded'
    topInsetDp: number
    rightInsetDp: number
    bottomInsetDp: number
    leftInsetDp: number
    imeBottomDp: number
    imeVisible: boolean
    foldState: 'none' | 'flat' | 'half-opened'
    foldOrientation: 'none' | 'vertical' | 'horizontal'
    isSeparating: boolean
}

type NativeDroverAndroid = {
    copyText?: (text: string) => Promise<void>
    revealComposerCaret?: () => void
    setSystemBarStyle?: (light: boolean) => void
    setBackHandlingEnabled?: (enabled: boolean) => void
    secureStatus?: () => Promise<SecureStorageStatus>
    secureGet?: (key: string) => Promise<string | null>
    secureSet?: (key: string, value: string) => Promise<void>
    secureRemove?: (key: string) => Promise<void>
    secureClearPrefix?: (prefix: string) => Promise<void>
    pickFile?: (options: PickFileRequest) => Promise<PickedAndroidFile | null>
    takePaste?: (ticket: number) => Promise<PickedAndroidFile | null>
    setPasteSession?: (session: number, tag: number) => void
    readFile?: (localId: string, offset: number, length: number) => Promise<string>
    releaseFile?: (localId: string) => Promise<void>
    saveFile?: (name: string, bytesBase64: string) => Promise<void>
    getWindowMetrics?: () => Promise<WindowFoldMetrics>
    addListener?: (eventName: string) => void
    removeListeners?: (count: number) => void
}

const native = (NativeModules.Drover ?? undefined) as NativeDroverAndroid | undefined
const events = native ? new NativeEventEmitter(native as never) : undefined
const httpNative = (NativeModules.DroverHttp ?? undefined) as
    | (AndroidStreamingNative & { liveTransport?: boolean })
    | undefined
const socketNative = (NativeModules.DroverSocket ?? undefined) as AndroidSocketNative | undefined
const voiceNative = (NativeModules.DroverVoice ?? undefined) as AndroidVoiceNativeModule | undefined

export function androidLiveTransportEnabled(): boolean {
    return httpNative?.liveTransport === true
}

export function androidHttpNative(): AndroidStreamingNative | undefined {
    if (!httpNative?.open || !httpNative.read || !httpNative.cancel) return undefined
    return httpNative
}

export function androidSocketNative(): AndroidSocketNative | undefined {
    if (!socketNative?.open || !socketNative.send || !socketNative.receive || !socketNative.close) {
        return undefined
    }
    return socketNative
}

export function androidVoiceNative(): AndroidVoiceNativeModule | undefined {
    if (
        !voiceNative?.snapshot ||
        !voiceNative.requestMicrophone ||
        !voiceNative.openSpeaker ||
        !voiceNative.openMicrophone
    ) {
        return undefined
    }
    return voiceNative
}

export function androidFilesNative(): {
    pick: (options: PickFileRequest) => Promise<PickedAndroidFile | null>
    takePaste?: (ticket: number) => Promise<PickedAndroidFile | null>
    read: (localId: string, offset: number, length: number) => Promise<string>
    release: (localId: string) => Promise<void>
    save?: (name: string, bytesBase64: string) => Promise<void>
} | undefined {
    if (!native?.pickFile || !native.readFile || !native.releaseFile) return undefined
    return {
        pick: (options) => native.pickFile!(options),
        takePaste: native.takePaste ? (ticket) => native.takePaste!(ticket) : undefined,
        read: (localId, offset, length) => native.readFile!(localId, offset, length),
        release: (localId) => native.releaseFile!(localId),
        save: native.saveFile ? (name, bytesBase64) => native.saveFile!(name, bytesBase64) : undefined,
    }
}

const backStack = createBackStack((depth) => {
    native?.setBackHandlingEnabled?.(depth > 0)
})

let backListenerRegistered = false
function ensureBackListener() {
    if (backListenerRegistered) return
    backListenerRegistered = true
    BackHandler.addEventListener('hardwareBackPress', () => backStack.dispatch())
}

// The Android host supplies files through Storage Access Framework (ACTION_OPEN_DOCUMENT).
// Pictures pasted into the composer, from the Paste action or a keyboard, arrive as one-use tickets.
export const composerTransfers = createComposerTransfers({
    native,
    events: events as ComposerPasteEvents | undefined,
    tagOf: (field) => findNodeHandle(field as Parameters<typeof findNodeHandle>[0]),
})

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

// Android keeps its own view stack via BackHandler rather than a browser unload event.
export function guardBrowserExit() {
    return undefined
}

export function revealComposerCaret() {
    native?.revealComposerCaret?.()
}

export function useBackAction(enabled: boolean, onBack: () => void) {
    const latest = useRef(onBack)
    latest.current = onBack
    useEffect(() => {
        if (!enabled) return
        ensureBackListener()
        return backStack.push(() => latest.current())
    }, [enabled])
}

export function syncSystemBars(light: boolean) {
    native?.setSystemBarStyle?.(light)
}

export function subscribeAndroidWindowMetrics(receive: (metrics: WindowFoldMetrics) => void) {
    if (!events) return () => {}
    const sub = events.addListener('droverWindowMetricsChanged', (value) => {
        if (value && typeof value === 'object') receive(value as WindowFoldMetrics)
    })
    return () => sub.remove()
}

export function subscribeAndroidHardwareKey(receive: (key: string) => void) {
    if (!events) return () => {}
    const sub = events.addListener('droverHardwareKey', (value) => {
        if (typeof value === 'string') receive(value)
    })
    return () => sub.remove()
}

export async function getAndroidWindowMetrics(): Promise<WindowFoldMetrics | null> {
    if (!native?.getWindowMetrics) return null
    return native.getWindowMetrics()
}

function createMemoryFallbackStorage(): SecureStorageBinding {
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

export function createAndroidSecureStorage(): SecureStorageBinding {
    if (!native?.secureGet || !native?.secureSet || !native?.secureRemove || !native?.secureClearPrefix) {
        return createMemoryFallbackStorage()
    }
    return {
        async status() {
            if (!native.secureStatus) return { available: true, sessionOnly: false }
            return native.secureStatus()
        },
        get: (key) => native.secureGet!(key),
        set: (key, value) => native.secureSet!(key, value),
        remove: (key) => native.secureRemove!(key),
        clearPrefix: (prefix) => native.secureClearPrefix!(prefix),
    }
}

/** Sample builds never read the bytes of a pasted picture, so its staged copy is released at once. */
export async function takeAndroidPaste(ticket: number): Promise<PickedAndroidFile | null> {
    if (!native?.takePaste) return { id: '', name: '', size: 0, contentType: '', kind: 'file', problem: 'Paste the image again.' }
    const picked = await native.takePaste(ticket)
    if (picked?.id) await native.releaseFile?.(picked.id)
    return picked
}

export async function pickAndroidFile(options: PickFileRequest): Promise<PickedAndroidFile | null> {
    if (!native?.pickFile) {
        return {
            id: '',
            name: '',
            size: 0,
            contentType: '',
            kind: 'file',
            problem: 'Android document picker is unavailable in this host.',
        }
    }
    return native.pickFile(options)
}
