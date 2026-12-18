export type BackHandlerFn = () => void

type Entry = {
    id: number
    handle: BackHandlerFn
}

export type BackStack = {
    push: (handle: BackHandlerFn) => () => void
    dispatch: () => boolean
    size: () => number
    clear: () => void
}

/**
 * Last-in-first-out stack for hardware back and predictive back gestures.
 * Innermost overlays or detail screens register after outer screens so pressing Back
 * dismisses one layer at a time and yields to Android when the stack is empty.
 */
export function createBackStack(onDepthChange?: (depth: number) => void): BackStack {
    let sequence = 0
    const entries: Entry[] = []

    function notify() {
        onDepthChange?.(entries.length)
    }

    return {
        push(handle: BackHandlerFn) {
            const id = ++sequence
            entries.push({ id, handle })
            notify()
            let active = true
            return () => {
                if (!active) return
                active = false
                const index = entries.findIndex((entry) => entry.id === id)
                if (index >= 0) {
                    entries.splice(index, 1)
                    notify()
                }
            }
        },
        dispatch() {
            const top = entries.at(-1)
            if (!top) return false
            top.handle()
            return true
        },
        size() {
            return entries.length
        },
        clear() {
            if (!entries.length) return
            entries.length = 0
            notify()
        },
    }
}
