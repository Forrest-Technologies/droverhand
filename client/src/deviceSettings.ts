import { NativeModules, Platform } from 'react-native'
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
