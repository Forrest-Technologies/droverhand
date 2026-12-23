/** One turn of the mouse wheel. A notch is 120, and up or right is positive. */
export type WheelTurn = { turn: number; sideways: boolean }

/** Browsers report the wheel on the element itself. Only Windows needs these three. */
export function watchWheel(_receive: (wheel: WheelTurn) => void) {
    return () => {}
}

export function holdWheel(_hold: boolean) {}

/** Whether a view holds the wheel. The list around it must not scroll meanwhile. */
export function useWheelHeld() {
    return false
}
