type Input = { wheel: (notches: number, at: { x: number; y: number }) => void }
type Wheel = { deltaY: number; clientX: number; clientY: number; preventDefault: () => void }
type Box = {
    scrollLeft: number
    scrollTop: number
    getBoundingClientRect: () => { left: number; top: number }
    addEventListener: (type: string, listen: (event: Wheel) => void, options?: { passive: boolean }) => void
    removeEventListener: (type: string, listen: (event: Wheel) => void) => void
}

export function watchDrawing(node: unknown, input: Input) {
    const box = node as Box
    function wheel(event: Wheel) {
        event.preventDefault()
        const { left, top } = box.getBoundingClientRect()
        if (event.deltaY) input.wheel(event.deltaY < 0 ? 1 : -1, { x: event.clientX - left, y: event.clientY - top })
    }
    // The browser scrolls a focused dot into view inside the box. The drawing moves there itself.
    function hold() {
        box.scrollLeft = 0
        box.scrollTop = 0
    }
    box.addEventListener('wheel', wheel, { passive: false })
    box.addEventListener('scroll', hold)
    return () => {
        box.removeEventListener('wheel', wheel)
        box.removeEventListener('scroll', hold)
    }
}
