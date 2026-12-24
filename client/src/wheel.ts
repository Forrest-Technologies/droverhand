import type { ComponentRef } from 'react'
import type { View } from 'react-native'

export type WheelView = ComponentRef<typeof View> | null
/** One turn of the mouse wheel. A notch is 120, and up or right is positive. */
export type WheelTurn = { turn: number; sideways: boolean }
/** Where the mouse is, counted from the corner of the view. */
export type WheelPlace = { x: number; y: number }

/** Browsers report the wheel on the element itself. Only Windows needs these three. */
export function watchWheel(_view: WheelView, _receive: (wheel: WheelTurn & WheelPlace) => void) {
    return () => {}
}

export function holdWheel(_hold: boolean) {}

/** Whether a view holds the wheel. The list around it must not scroll meanwhile. */
export function useWheelHeld() {
    return false
}
