import { useEffect, useState } from 'react'
import { NativeModules, Platform, Settings } from 'react-native'
import type { SendShortcut } from './typing'

const host = NativeModules.Drover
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
