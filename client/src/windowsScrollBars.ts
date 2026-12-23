type Size = { width: number; height: number }
export type ScrollBars = { down: boolean; across: boolean }

/**
 * Says which scroll bars a view should ask Windows for. Windows hides a bar for good once it finds that
 * everything fits, also for a moment between two sizes, and only looks again when the bar is asked for
 * anew. So a bar is asked for while there is something to scroll, and again when Windows may have hidden it.
 * `mounted` answers when Windows has every view that was sent to it before.
 */
export function watchScrollBars(mounted: () => Promise<void>, show: (bars: ScrollBars) => void) {
    let frame: Size | undefined
    let content: Size | undefined
    // The largest frame and the smallest content since the last look.
    let largest: Size | undefined
    let smallest: Size | undefined
    let bars: ScrollBars = { down: false, across: false }
    let looking = false
    let changed = false
    let rescaled = false
    let stopped = false
    function update(next: ScrollBars) {
        if (next.down === bars.down && next.across === bars.across) return
        bars = next
        show(next)
    }
    function find(side: keyof Size, shown: boolean) {
        const needed = !!frame && !!content && content[side] > frame[side] + 1
        const hidden = rescaled || (!!largest && !!smallest && smallest[side] <= largest[side])
        return { needed, lost: needed && shown && hidden }
    }
    async function look() {
        changed = true
        if (looking) return
        looking = true
        while (changed) {
            changed = false
            await mounted()
            if (stopped) return
            const down = find('height', bars.down)
            const across = find('width', bars.across)
            largest = frame
            smallest = content
            rescaled = false
            if (down.lost || across.lost) {
                update({ down: down.needed && !down.lost, across: across.needed && !across.lost })
                // React may send this change only after the first question, so a second one follows.
                await mounted()
                await mounted()
                if (stopped) return
            }
            update({ down: down.needed, across: across.needed })
        }
        looking = false
    }
    const edge = (pick: (...sizes: number[]) => number, a: Size, b: Size = a) =>
        ({ width: pick(a.width, b.width), height: pick(a.height, b.height) })
    return {
        framed(size: Size) {
            frame = size
            largest = edge(Math.max, size, largest)
            void look()
        },
        filled(size: Size) {
            content = size
            smallest = edge(Math.min, size, smallest)
            void look()
        },
        /** Another display scale can hide a bar too. */
        rescale() {
            rescaled = true
            void look()
        },
        stop() { stopped = true },
    }
}
