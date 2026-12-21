// Browser live-avatar picture bus. The call port publishes JPEG bytes; the screen subscribes.
// A new subscriber immediately receives the current picture, or null when none is showing.

import { createAvatarSync, type AvatarSyncClock } from './avatarSync.ts'
import type { AvatarPort, AvatarTiming } from './ports.ts'

export type BrowserAvatarListener = (frame: Uint8Array | null) => void

export type BrowserAvatarPort = AvatarPort & {
    readonly face: 'still' | 'live' | 'stalled'
    dropPending(): void
    tick(): void
    close(): void
}

type BrowserAvatarBus = {
    generation: number
    frame: Uint8Array | null
    listeners: Set<BrowserAvatarListener>
}

const bus: BrowserAvatarBus = {
    generation: 0,
    frame: null,
    listeners: new Set(),
}

/**
 * Subscribe to the current browser call's live JPEG, or null to clear.
 * The listener is invoked once on subscribe so a remounted surface can redraw
 * after status polling or re-expanding the call.
 */
export function subscribeBrowserAvatar(listener: BrowserAvatarListener): () => void {
    bus.listeners.add(listener)
    listener(copyFrame(bus.frame))
    return () => {
        bus.listeners.delete(listener)
    }
}

/** Visible for tests: the generation a late publisher must still own. */
export function browserAvatarGeneration(): number {
    return bus.generation
}

export function createBrowserAvatar(
    options: {
        reducedMotion?: boolean
        narrow?: boolean
        offersVideo?: boolean
        policyAllowsAvatar?: boolean
        playedMs?: () => number
        clock?: AvatarSyncClock
    } = {},
): BrowserAvatarPort {
    const generation = ++bus.generation
    publish(generation, null)
    const liveAllowed =
        options.offersVideo === true && options.policyAllowsAvatar !== false && options.reducedMotion !== true
    let face: BrowserAvatarPort['face'] = 'still'
    let closed = false
    const sync = createAvatarSync({
        playedMs: options.playedMs ?? (() => 0),
        clock: options.clock,
        present(jpeg) {
            if (closed || generation !== bus.generation || !liveAllowed) return false
            face = 'live'
            publish(generation, jpeg)
            return true
        },
    })
    const port: BrowserAvatarPort = {
        reducedMotion: options.reducedMotion === true,
        narrow: options.narrow === true,
        offersVideo: liveAllowed,
        policyAllowsAvatar: options.policyAllowsAvatar === true,
        get face() {
            return face
        },
        showStill() {
            sync.clear()
            face = 'still'
            publish(generation, null)
        },
        showLive(jpeg: Uint8Array, timing: AvatarTiming) {
            if (closed || generation !== bus.generation) return
            if (!liveAllowed || jpeg.byteLength === 0) {
                sync.clear()
                face = 'still'
                publish(generation, null)
                return
            }
            if (!sync.offer(jpeg, timing)) {
                face = 'still'
                publish(generation, null)
            }
        },
        showStalled() {
            sync.clear()
            face = 'stalled'
            publish(generation, null)
        },
        dropPending() {
            sync.dropPending()
        },
        tick() {
            sync.tick()
        },
        close() {
            if (closed) return
            closed = true
            sync.close()
            face = 'still'
            publish(generation, null)
        },
    }
    return port
}

function publish(generation: number, frame: Uint8Array | null) {
    if (generation !== bus.generation) return
    bus.frame = frame ? frame.slice() : null
    const snapshot = copyFrame(bus.frame)
    for (const listener of [...bus.listeners]) listener(snapshot)
}

function copyFrame(frame: Uint8Array | null): Uint8Array | null {
    return frame ? frame.slice() : null
}
