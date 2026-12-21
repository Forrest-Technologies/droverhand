// Bounded live-avatar presentation, timed to played audio. Apple keeps its own path.

import { limits } from './frames.ts'
import type { AvatarTiming } from './ports.ts'
import { acceptAvatarJpeg } from './jpeg.ts'

export const avatarSyncLimits = {
    maxQueued: limits.maxAvatarFramesInFlight,
    aheadMs: 1000,
    playbackStallMs: 250,
    tickMs: 20,
} as const

export type AvatarSyncClock = {
    now(): number
    every(milliseconds: number, tick: () => void): () => void
}

export type AvatarSync = {
    offer(jpeg: Uint8Array, timing: AvatarTiming): boolean
    dropPending(): void
    clear(): void
    tick(): void
    close(): void
}

type QueuedPicture = {
    jpeg: Uint8Array
    answer: number | null
    audioMs: number
}

/**
 * Holds pictures until `playedMs` reaches the picture's speech position.
 * At most three pictures wait. If playback stops or video runs more than a
 * second ahead, the newest picture shows so the call can recover.
 */
export function createAvatarSync(options: {
    playedMs: () => number
    present: (jpeg: Uint8Array) => boolean
    clock?: AvatarSyncClock
}): AvatarSync {
    const clock = options.clock ?? defaultClock()
    const queued: QueuedPicture[] = []
    let originPlayed = 0
    let lastAnswer: number | null = null
    let lastPlayed = 0
    let lastAdvanceAt = 0
    let stopTick: (() => void) | null = null
    let closed = false

    const speechMs = () => Math.max(0, readPlayed() - originPlayed)

    const readPlayed = () => {
        const value = options.playedMs()
        return Number.isFinite(value) && value > 0 ? value : 0
    }

    const arm = () => {
        if (closed || stopTick || queued.length === 0) return
        stopTick = clock.every(avatarSyncLimits.tickMs, () => drain())
    }

    const disarm = () => {
        stopTick?.()
        stopTick = null
    }

    const present = (jpeg: Uint8Array) => options.present(jpeg) === true

    const recover = (played: number, now: number) => {
        if (queued.length === 0) return false
        const newest = queued[queued.length - 1]
        if (!newest) return false
        if (newest.audioMs - speechMs() > avatarSyncLimits.aheadMs) return true
        if (played > lastPlayed) {
            lastPlayed = played
            lastAdvanceAt = now
            return false
        }
        return lastAdvanceAt !== 0 && now - lastAdvanceAt >= avatarSyncLimits.playbackStallMs
    }

    const drain = () => {
        if (closed) return
        const played = readPlayed()
        const now = clock.now()
        if (played > lastPlayed) {
            lastPlayed = played
            lastAdvanceAt = now
        } else if (lastAdvanceAt === 0) {
            lastPlayed = played
            lastAdvanceAt = now
        }
        if (recover(played, now)) {
            const newest = queued[queued.length - 1]
            queued.length = 0
            disarm()
            if (newest) present(newest.jpeg)
            return
        }
        const heard = speechMs()
        let latest: QueuedPicture | null = null
        while (queued.length > 0) {
            const next = queued[0]
            if (!next || next.audioMs > heard) break
            queued.shift()
            latest = next
        }
        if (latest) present(latest.jpeg)
        if (queued.length === 0) disarm()
    }

    return {
        offer(jpeg, timing) {
            if (closed) return false
            const picture = acceptAvatarJpeg(jpeg)
            if (!picture) return false
            if (timing.answer !== lastAnswer) {
                lastAnswer = timing.answer
                originPlayed = readPlayed()
                queued.length = 0
            }
            if (timing.audioMs === null || !Number.isFinite(timing.audioMs)) {
                queued.length = 0
                disarm()
                return present(picture)
            }
            queued.push({ jpeg: picture, answer: timing.answer, audioMs: timing.audioMs })
            while (queued.length > avatarSyncLimits.maxQueued) queued.shift()
            drain()
            arm()
            return true
        },
        dropPending() {
            queued.length = 0
            disarm()
        },
        clear() {
            queued.length = 0
            lastAnswer = null
            originPlayed = readPlayed()
            disarm()
        },
        tick() {
            drain()
        },
        close() {
            closed = true
            queued.length = 0
            disarm()
        },
    }
}

function defaultClock(): AvatarSyncClock {
    return {
        now() {
            return Date.now()
        },
        every(milliseconds, tick) {
            const timer = setInterval(tick, milliseconds) as ReturnType<typeof setInterval> & { unref?: () => void }
            timer.unref?.()
            return () => clearInterval(timer)
        },
    }
}
