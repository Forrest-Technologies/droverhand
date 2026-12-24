import { watchWheel, type WheelPlace, type WheelView } from './wheel'

type Input = { wheel: (up: boolean, at: WheelPlace) => void }

const notch = 120

/** A touchpad sends many small turns, so they are added up to one notch of a wheel. */
export function watchDrawing(node: unknown, input: Input) {
    let turned = 0
    return watchWheel(node as WheelView, ({ turn, sideways, x, y }) => {
        if (sideways) return
        turned = turned * turn < 0 ? turn : turned + turn
        if (Math.abs(turned) < notch) return
        input.wheel(turned > 0, { x, y })
        turned = 0
    })
}
