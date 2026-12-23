import { useSyncExternalStore } from 'react'
import { NativeEventEmitter } from 'react-native'
import type { WheelTurn } from './wheel'

/**
 * React Native for Windows tells no view about the wheel, so the host does. A list that can scroll
 * takes the wheel before the host hears of it, so a view that wants it holds it first.
 */
export function watchWheel(receive: (wheel: WheelTurn) => void) {
    const sub = new NativeEventEmitter().addListener('droverWheel', (wheel) => receive(wheel as WheelTurn))
    return () => sub.remove()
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
