type Input = { wheel: (notches: number, at: { x: number; y: number }) => void }

/** The wheel over a drawing. A device without one has the fingers and the buttons. */
export function watchDrawing(_node: unknown, _input: Input) {
    return () => {}
}
