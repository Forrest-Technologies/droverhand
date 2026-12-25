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
    /** Authorized bot that owns the watched run. Missing means do not show. */
    botOf?(runId: string): Promise<string | undefined>
    /** Per-bot mute. Missing lookup fails closed when `botOf` is set. */
    notifies?(botId: string): Promise<boolean>
    /** Test seam. Defaults to two minutes, matching native expiry. */
    lifetimeMs?: number
    schedule?(task: () => void, ms: number): () => void
}

/** `left` is set while nobody watches the run. */
type Held = { runId: string; status: string; botId?: string; left?: boolean }

const terminal = new Set(['completed', 'failed', 'cancelled'])

/** Native Android and iOS expire a stale ongoing surface after this long without a phase change. */
export const RUN_STATUS_LIFETIME_MS = 120_000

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

function defaultSchedule(task: () => void, ms: number): () => void {
    const timer = setTimeout(task, ms)
    const held = timer as unknown as { unref?: () => void }
    held.unref?.()
    return () => clearTimeout(timer)
}

export function createRunStatus(options: RunStatusOptions) {
    let chain = Promise.resolve()
    let work = 0
    let held: Held | null = null
    let shown: { runId: string; state: RunStatusPhase } | null = null
    let ended: string | null = null
    let expired: { runId: string; state: RunStatusPhase } | null = null
    let cancelExpiry: (() => void) | null = null
    const bots = new Map<string, string>()
    const mutes = new Map<string, boolean>()
    const lifetime = options.lifetimeMs ?? RUN_STATUS_LIFETIME_MS
    const schedule = options.schedule ?? defaultSchedule

    options.session.onReset(() => {
        held = null
        shown = null
        ended = null
        expired = null
        bots.clear()
        mutes.clear()
        stopExpiry()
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

    function stopExpiry(): void {
        cancelExpiry?.()
        cancelExpiry = null
    }

    function armExpiry(runId: string, state: RunStatusPhase, stamp: number, generation: number): void {
        stopExpiry()
        cancelExpiry = schedule(() => {
            void enqueue(() => expire(runId, state, stamp, generation))
        }, lifetime)
    }

    async function expire(
        runId: string,
        state: RunStatusPhase,
        stamp: number,
        generation: number,
    ): Promise<void> {
        if (stamp !== work || options.session.generation !== generation) return
        if (shown?.runId !== runId || shown.state !== state) return
        shown = null
        expired = { runId, state }
        stopExpiry()
        await endNative(runId)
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

    async function botFor(runId: string, stamp: number, generation: number): Promise<string | undefined> {
        if (!options.botOf) return undefined
        const cached = bots.get(runId)
        if (cached) return cached
        let botId: string | undefined
        try {
            botId = await options.botOf(runId)
        } catch {
            botId = undefined
        }
        if (stamp !== work || options.session.generation !== generation) return undefined
        if (!botId || !isUuid(botId)) return undefined
        bots.set(runId, botId)
        return botId
    }

    async function botAllows(botId: string, stamp: number, generation: number): Promise<boolean> {
        if (!options.notifies) return false
        const cached = mutes.get(botId)
        if (cached !== undefined) return cached
        let notifies = false
        try {
            notifies = await options.notifies(botId)
        } catch {
            return false
        }
        if (stamp !== work || options.session.generation !== generation) return false
        mutes.set(botId, notifies === true)
        return notifies === true
    }

    async function hideShown(): Promise<void> {
        if (!shown) return
        shown = null
        stopExpiry()
        await clearNative()
    }

    async function permitted(
        runId: string,
        stamp: number,
        generation: number,
    ): Promise<{ botId?: string } | null> {
        if (!(await allowed(stamp, generation))) return null
        if (!options.botOf && !options.notifies) return {}
        const botId = held?.botId ?? (await botFor(runId, stamp, generation))
        if (!botId) return null
        if (held?.runId === runId) held = { ...held, botId }
        if (!(await botAllows(botId, stamp, generation))) return null
        return { botId }
    }

    async function apply(runId: string, status: string, generation: number): Promise<void> {
        if (!isUuid(runId) || generation !== options.session.generation) return
        if (ended === runId && !isTerminalRunStatus(status)) return
        held = { runId, status, botId: held?.runId === runId ? held.botId : bots.get(runId) }
        const stamp = work
        if (isTerminalRunStatus(status)) {
            if (ended === runId && shown?.runId !== runId) {
                held = null
                return
            }
            ended = runId
            expired = null
            const visible = shown?.runId === runId
            if (visible) shown = null
            if (held?.runId === runId) held = null
            stopExpiry()
            if (visible) await endNative(runId)
            return
        }
        const phase = runStatusPhase(status)
        if (!phase) return
        if (expired?.runId === runId && expired.state === phase) return
        if (expired?.runId === runId && expired.state !== phase) expired = null
        const host = await native()
        if (!host) return
        if (!(await permitted(runId, stamp, generation))) {
            if (stamp === work && shown) await hideShown()
            return
        }
        if (shown?.runId === runId && shown.state === phase) return
        if (shown && shown.runId !== runId) {
            const previous = shown.runId
            shown = null
            stopExpiry()
            await endNative(previous)
            if (stamp !== work || options.session.generation !== generation) return
        }
        if (!(await permitted(runId, stamp, generation))) return
        try {
            await host.show(runId, phase)
        } catch {
            return
        }
        if (stamp !== work || options.session.generation !== generation || !authorized()) {
            shown = null
            stopExpiry()
            await clearNative()
            return
        }
        shown = { runId, state: phase }
        ended = null
        armExpiry(runId, phase, stamp, generation)
    }

    return {
        /** A new authorized watch may report the same run UUID again. */
        attach(runId: string): Promise<void> {
            return enqueue(async () => {
                if (ended === runId) ended = null
                if (expired?.runId === runId) expired = null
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
                expired = null
                stopExpiry()
                if (visible) await endNative(runId)
            })
        },
        /**
         * The conversation watch also stops when the app backgrounds, so an abort
         * keeps the last shown phase. Native presentation expires a stale surface.
         */
        abort(runId: string): Promise<void> {
            return enqueue(async () => {
                if (held?.runId === runId) held = { ...held, left: true }
            })
        },
        /** The inbox signal of a run. A run that is still watched says itself that it waits. */
        signalled(runId: string, kind: string): Promise<void> {
            const generation = options.session.generation
            return enqueue(async () => {
                if (held?.runId !== runId && shown?.runId !== runId) return
                if (kind === 'run.finished') {
                    const other = held?.runId === runId ? null : held
                    await apply(runId, 'completed', generation)
                    if (other && generation === options.session.generation) held = other
                } else if (kind === 'approval.waiting' && held?.runId === runId && held.left) {
                    await apply(runId, 'waiting', generation)
                    if (held?.runId === runId) held = { ...held, left: true }
                }
            })
        },
        consentChanged(): Promise<void> {
            return enqueue(async () => {
                const current = held
                if (!current) {
                    if (!shown) return
                    await hideShown()
                    return
                }
                await apply(current.runId, current.status, options.session.generation)
            })
        },
        /** A per-bot mute change hides or restores the held run without a new watch. */
        botNotifyChanged(botId: string, notifies: boolean): Promise<void> {
            return enqueue(async () => {
                if (!isUuid(botId)) return
                mutes.set(botId, notifies)
                const current = held
                if (!current) {
                    if (!shown) return
                    if (!notifies) await hideShown()
                    return
                }
                const heldBot = current.botId ?? bots.get(current.runId)
                if (heldBot && heldBot !== botId) return
                await apply(current.runId, current.status, options.session.generation)
            })
        },
        /** A wake means the person is being notified of an outcome. Drop the ongoing surface. */
        pushArrived(): Promise<void> {
            return enqueue(async () => {
                const runId = shown?.runId ?? held?.runId
                if (!runId) return
                const visible = shown?.runId === runId
                if (held?.runId === runId) held = null
                if (visible) shown = null
                ended = runId
                expired = null
                stopExpiry()
                if (visible) await endNative(runId)
            })
        },
        idle(): Promise<void> {
            return chain
        },
    }
}
