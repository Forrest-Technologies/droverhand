import { useSyncExternalStore } from 'react'
import { NativeEventEmitter } from 'react-native'
import type { WheelTurn } from './wheel'
import { windowsModule } from './windowsNative'

const native = windowsModule<{ holdWheel(hold: boolean): void }>('Drover')

/** React Native for Windows tells no view about the wheel, so the host does. */
export function watchWheel(receive: (wheel: WheelTurn) => void) {
    const sub = new NativeEventEmitter().addListener('droverWheel', (wheel) => receive(wheel as WheelTurn))
    return () => sub.remove()
}

let held = false
const listeners = new Set<() => void>()

/** While held, the wheel scrolls nothing in the app. */
export function holdWheel(hold: boolean) {
    native.holdWheel(hold)
    held = hold
    for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
}

/** A list that can scroll takes the wheel before the app sees it, so the list around the view must stop. */
export function useWheelHeld() {
    return useSyncExternalStore(subscribe, () => held)
}
