// Shared nonvisual lifecycle for an optional native active-run surface.
// The native module receives only an opaque run UUID and running|waiting.
// Message text, bot names, tool output, and status reasons never cross.

import { isUuid } from './chatCards.ts'

export type RunStatusPhase = 'running' | 'waiting'

export type RunStatusNative = {
    show(runId: string, state: RunStatusPhase): Promise<void>
    end(runId: string): Promise<void>
    clear(): Promise<void>
}

export type RunStatusSession = {
    origin: string | null
    person: { userId: string } | null
    spaceId: string | null
    generation: number
    onReset(listener: () => void): () => void
}

export type RunStatusOptions = {
    session: RunStatusSession
    native(): RunStatusNative | undefined
    /** Account notification consent. Never prompts and never registers a device. */
    consented(): Promise<boolean>
}

type Held = { runId: string; status: string }

const terminal = new Set(['completed', 'failed', 'cancelled'])

export function runStatusPhase(status: string): RunStatusPhase | null {
    if (status === 'running' || status === 'waiting') return status
    return null
}

export function isTerminalRunStatus(status: string): boolean {
    return terminal.has(status)
}

export function usableRunStatusNative(value: unknown): RunStatusNative | undefined {
    if (!value || typeof value !== 'object') return undefined
    const native = value as RunStatusNative
    if (typeof native.show !== 'function' || typeof native.end !== 'function' || typeof native.clear !== 'function') {
        return undefined
    }
    return native
}

/**
 * Looks up optional `DroverRunStatus`. React Native exposes native modules on
 * `nativeModuleProxy` / `__turboModuleProxy`, which is the same object as
 * `NativeModules` on current hosts. Node tests and the browser stay unavailable.
 */
export function readSharedRunStatusNative(): RunStatusNative | undefined {
    const host = globalThis as {
        NativeModules?: { DroverRunStatus?: unknown }
        nativeModuleProxy?: { DroverRunStatus?: unknown }
        __turboModuleProxy?: (name: string) => unknown
    }
    const direct = usableRunStatusNative(host.NativeModules?.DroverRunStatus)
    if (direct) return direct
    const proxy = usableRunStatusNative(host.nativeModuleProxy?.DroverRunStatus)
    if (proxy) return proxy
    try {
        return usableRunStatusNative(host.__turboModuleProxy?.('DroverRunStatus'))
    } catch {
        return undefined
    }
}

export function createRunStatus(options: RunStatusOptions) {
    let chain = Promise.resolve()
    let work = 0
    let held: Held | null = null
    let shown: { runId: string; state: RunStatusPhase } | null = null
    let ended: string | null = null

    options.session.onReset(() => {
        held = null
        shown = null
        ended = null
        work += 1
        void enqueue(() => clearNative())
    })

    function enqueue(task: () => Promise<void>): Promise<void> {
        const next = chain.then(task, task)
        chain = next.then(
            () => undefined,
            () => undefined,
        )
        return next
    }

    function authorized(): boolean {
        return Boolean(options.session.origin && options.session.person?.userId && options.session.spaceId)
    }

    async function native(): Promise<RunStatusNative | undefined> {
        try {
            return usableRunStatusNative(options.native())
        } catch {
            return undefined
        }
    }

    async function quietly(call: () => Promise<void>): Promise<void> {
        try {
            await call()
        } catch {
            // A missing or failing native surface must not break the watched run.
        }
    }

    async function clearNative(): Promise<void> {
        const host = await native()
        if (!host) return
        await quietly(() => host.clear())
    }

    async function endNative(runId: string): Promise<void> {
        const host = await native()
        if (!host) return
        await quietly(() => host.end(runId))
    }

    async function allowed(stamp: number, generation: number): Promise<boolean> {
        if (stamp !== work || options.session.generation !== generation || !authorized()) return false
        let consented = false
        try {
            consented = await options.consented()
        } catch {
            consented = false
        }
        return consented && stamp === work && options.session.generation === generation && authorized()
    }

    async function apply(runId: string, status: string, generation: number): Promise<void> {
        if (!isUuid(runId) || generation !== options.session.generation) return
        if (ended === runId && !isTerminalRunStatus(status)) return
        held = { runId, status }
        const stamp = work
        if (isTerminalRunStatus(status)) {
            if (ended === runId && shown?.runId !== runId) {
                held = null
                return
            }
            ended = runId
            const visible = shown?.runId === runId
            if (visible) shown = null
            if (held?.runId === runId) held = null
            if (visible) await endNative(runId)
            return
        }
        const phase = runStatusPhase(status)
        if (!phase) return
        if (!(await allowed(stamp, generation))) {
            if (stamp === work && shown) {
                shown = null
                await clearNative()
            }
            return
        }
        if (shown?.runId === runId && shown.state === phase) return
        if (shown && shown.runId !== runId) {
            const previous = shown.runId
            shown = null
            await endNative(previous)
            if (stamp !== work || options.session.generation !== generation) return
        }
        const host = await native()
        if (!host) return
        if (!(await allowed(stamp, generation))) return
        try {
            await host.show(runId, phase)
        } catch {
            return
        }
        if (stamp !== work || options.session.generation !== generation || !authorized()) {
            shown = null
            await clearNative()
            return
        }
        shown = { runId, state: phase }
        ended = null
    }

    return {
        /** A new authorized watch may report the same run UUID again. */
        attach(runId: string): Promise<void> {
            return enqueue(async () => {
                if (ended === runId) ended = null
            })
        },
        observe(runId: string, status: string): Promise<void> {
            const generation = options.session.generation
            return enqueue(() => apply(runId, status, generation))
        },
        finish(runId: string, status: string): Promise<void> {
            const generation = options.session.generation
            return enqueue(() => apply(runId, status, generation))
        },
        /** A refused or unreadable watch must not leave a native surface up. */
        fail(runId: string): Promise<void> {
            const generation = options.session.generation
            return enqueue(async () => {
                if (!isUuid(runId) || generation !== options.session.generation) return
                const visible = shown?.runId === runId
                if (held?.runId === runId) held = null
                if (visible) shown = null
                ended = runId
                if (visible) await endNative(runId)
            })
        },
        /**
         * The conversation watch also stops when the app backgrounds, so an abort
         * keeps the last shown phase. Native presentation expires a stale surface.
         */
        abort(_runId: string): Promise<void> {
            return enqueue(async () => undefined)
        },
        consentChanged(): Promise<void> {
            return enqueue(async () => {
                const current = held
                if (!current) {
                    if (!shown) return
                    shown = null
                    await clearNative()
                    return
                }
                await apply(current.runId, current.status, options.session.generation)
            })
        },
        idle(): Promise<void> {
            return chain
        },
    }
}
