// Keeps the place a list is on its way to. A scroll event from before the move can still arrive on a busy
// computer. It says where the list was, so it must not replace where it is going.
export function createSeek(at: { current: number }, frame: (run: () => void) => void, scroll: (offset: number) => void) {
    let waiting = 0
    return {
        to(offset: number) {
            at.current = offset
            waiting++
            frame(() => {
                waiting--
                scroll(offset)
            })
        },
        /** The list says where it is. A person's own scrolling always counts. */
        heard(offset: number, byHand: boolean) {
            if (byHand || !waiting) at.current = Math.max(0, offset)
        },
    }
}
