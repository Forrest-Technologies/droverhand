import { useSyncExternalStore } from 'react'
import { NativeEventEmitter, findNodeHandle } from 'react-native'
import type { WheelPlace, WheelTurn, WheelView } from './wheel'
import { windowsModule } from './windowsNative'

const native = windowsModule<{ watchWheel(view: number, on: boolean): void }>('Drover')

/**
 * React Native for Windows tells no view about the wheel, so the host does. A list that can scroll
 * takes the wheel before any view hears of it, so a view that wants it holds it first.
 */
export function watchWheel(view: WheelView, receive: (wheel: WheelTurn & WheelPlace) => void) {
    const tag = findNodeHandle(view)
    if (tag === null) return () => {}
    const sub = new NativeEventEmitter().addListener('droverWheel', (event) => {
        const wheel = event as WheelTurn & WheelPlace & { view: number }
        if (wheel.view === tag) receive(wheel)
    })
    native.watchWheel(tag, true)
    return () => {
        sub.remove()
        native.watchWheel(tag, false)
    }
}

let held = false
const listeners = new Set<() => void>()

/** Keeps the list around a view from scrolling. */
export function holdWheel(hold: boolean) {
    held = hold
    for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
}

/** Whether a view holds the wheel. The list around it must not scroll meanwhile. */
export function useWheelHeld() {
    return useSyncExternalStore(subscribe, () => held)
}
