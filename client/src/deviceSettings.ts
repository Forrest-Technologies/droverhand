import { parseOrigin } from './origin'
import { useEffect, useState } from 'react'
import { DeviceEventEmitter, NativeModules, Platform, Settings } from 'react-native'
import type { SendShortcut } from './typing'

const host = NativeModules.Drover

/** The native field keeps focus while its list owns unmodified hardware keys. */
export function composerListKeys(steer: (key: string) => void) {
    if (Platform.OS !== 'ios' && Platform.OS !== 'android') return
    const listener = DeviceEventEmitter.addListener('composerChoice', steer)
    host?.setComposerList?.(true)
    return () => {
        host?.setComposerList?.(false)
        listener.remove()
    }
}

const desktop = Platform.OS === 'ios' && Platform.isMacCatalyst
export const platformName = desktop ? 'Mac Catalyst' : Platform.OS === 'ios' ? 'iOS' : 'Android'

export function keyboardShortcuts() {
    return desktop && !!host?.setSendShortcut
}

export function syncShortcut(shortcut: SendShortcut) {
    if (keyboardShortcuts()) host.setSendShortcut(shortcut)
}

export async function buildInfo(): Promise<{ version: string; build: string }> {
    return host.appBuild()
}

export async function notices(): Promise<string> {
    return host.thirdPartyNotices()
}

const zoomKey = 'DroverWorkspaceZoom'

function currentZoom() {
    const step = desktop && Settings.get(zoomKey)
    return typeof step === 'number' && Number.isInteger(step) && step >= -2 && step <= 5 ? 1 + step / 10 : 1
}

export function useWorkspaceZoom() {
    const [zoom, setZoom] = useState(currentZoom)
    useEffect(() => {
        if (!desktop) return
        const watch = Settings.watchKeys(zoomKey, () => setZoom(currentZoom()))
        return () => Settings.clearWatch(watch)
    }, [])
    return zoom
}

export const notificationOffers = {
    async read(key: string): Promise<unknown> {
        return Platform.OS === 'android' ? host.secureGet(key) : Settings.get(key)
    },
    async save(key: string, value: string): Promise<void> {
        if (Platform.OS === 'android') await host.secureSet(key, value)
        else Settings.set({ [key]: value })
    },
}

function contentKey(address: string, user: string) {
    return 'drover.notificationContent.' + JSON.stringify([parseOrigin(address), user])
}

export const backgroundPreviews = !!NativeModules.DroverPush?.previews

export const notificationContent = {
    async read(address: string, user: string): Promise<unknown> {
        return host.secureGet(contentKey(address, user))
    },
    async save(address: string, user: string, level: string) {
        await host.secureSet(contentKey(address, user), level)
    },
}
