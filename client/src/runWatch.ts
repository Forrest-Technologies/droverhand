// Holds one run's reduced activity and SSE cursor for the life of a session.
// A later watch of the same run continues from that cursor. Nothing here is written to disk.

import { liveRun, type LiveRun } from './view.ts'

export type HeldRun = {
    live: LiveRun
    generation: number
}

export function createRunWatch() {
    const held = new Map<string, HeldRun>()

    function take(runId: string, generation: number): HeldRun {
        const current = held.get(runId)
        if (current && current.generation === generation) return current
        const next = { live: liveRun(), generation }
        held.set(runId, next)
        return next
    }

    function drop(runId: string) {
        held.delete(runId)
    }

    function clear() {
        held.clear()
    }

    return { take, drop, clear }
}
