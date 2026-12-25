import { useEffect, useState } from 'react'
import { AccessibilityInfo, NativeEventEmitter } from 'react-native'
import type { SendShortcut } from './typing'
import { windowsModule } from './windowsNative'

const native = windowsModule<{
    appBuild(): Promise<{ version: string; build: string }>
    thirdPartyNotices(): Promise<string>
    secureGet(key: string): Promise<string | null>
    secureSet(key: string, value: string): Promise<void>
    zoomStep(): number
}>('Drover')

export const platformName = 'Windows'

export function keyboardShortcuts() {
    return true
}

/** The composer passes the chosen shortcut to its own text field. */
export function syncShortcut(_shortcut: SendShortcut) {}

// The field handles these keys directly.
export function composerListKeys(_steer: (key: string) => void) {}

export function buildInfo() {
    return native.appBuild()
}

export function notices() {
    return native.thirdPartyNotices()
}

function scale(step: unknown) {
    return typeof step === 'number' && Number.isInteger(step) && step >= -2 && step <= 5 ? 1 + step / 10 : 1
}

/** Ctrl+Plus, Ctrl+Minus and Ctrl+0. The host keeps the step between launches. */
export function useWorkspaceZoom() {
    const [zoom, setZoom] = useState(() => scale(native.zoomStep()))
    useEffect(() => {
        const sub = new NativeEventEmitter().addListener('droverZoom', (step) => {
            setZoom(scale(step))
            AccessibilityInfo.announceForAccessibility('Zoom ' + Math.round(scale(step) * 100) + ' percent')
        })
        return () => sub.remove()
    }, [])
    return zoom
}

// Windows already shows local alerts while the app is open.
export const notificationOffers = undefined

function contentKey(address: string, user: string) {
    return 'drover.notificationContent.' + JSON.stringify([address, user])
}

export const backgroundPreviews = true

export const notificationContent = {
    async read(address: string, user: string): Promise<unknown> {
        return native.secureGet(contentKey(address, user))
    },
    async save(address: string, user: string, level: string) {
        await native.secureSet(contentKey(address, user), level)
    },
}
