import { watchWheel, type WheelPlace, type WheelView } from './wheel'

type Input = { wheel: (notches: number, at: WheelPlace) => void }

const notch = 120

/** A touchpad sends many small turns, so they are added up to whole notches of a wheel. */
export function watchDrawing(node: unknown, input: Input) {
    let turned = 0
    return watchWheel(node as WheelView, ({ turn, sideways, x, y }) => {
        if (sideways) return
        turned = turned * turn < 0 ? turn : turned + turn
        const notches = Math.trunc(turned / notch)
        if (!notches) return
        turned -= notches * notch
        input.wheel(notches, { x, y })
    })
}
