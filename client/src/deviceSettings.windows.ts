import { useEffect, useState } from 'react'
import { AccessibilityInfo, NativeEventEmitter } from 'react-native'
import type { SendShortcut } from './typing'
import { windowsModule } from './windowsNative'

const native = windowsModule<{
    appBuild(): Promise<{ version: string; build: string }>
    thirdPartyNotices(): Promise<string>
    zoomStep(): number
}>('Drover')

export const platformName = 'Windows'

export function keyboardShortcuts() {
    return true
}

/** The composer passes the chosen shortcut to its own text field. */
export function syncShortcut(_shortcut: SendShortcut) {}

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
