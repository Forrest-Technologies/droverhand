// Read-only latest-page observation of one delegated thread.
// History reads stay on the scoped Request with delegated:true. Run watches,
// signals, seen marks, and writes stay with the primary conversation.

import type { History, Request } from './client.ts'
import { ApiError, isRetryable } from './http.ts'

export const delegatedWatchUnavailable = 'This work is unavailable. Return to the conversation.'
export const delegatedWatchFailed = 'Couldn’t open the work. Try again.'
export const delegatedWatchRefreshMs = 1000

const retryDelaysMs = [500, 1000, 2000] as const
const lostScope = new Set([
    'This request belongs to another space.',
    'This request belongs to another account.',
    'The session changed. Try again.',
    'The session changed. Reopen the bot.',
])

export function watchDelegatedWork({
    request,
    thread,
    onHistory,
    onError,
}: {
    request: Request
    thread: string
    onHistory: (history: History) => void
    onError: (message: string, retrying: boolean) => void
}): () => void {
    let live = true
    let epoch = 0
    let busy = false
    let failures = 0
    let timer: ReturnType<typeof setTimeout> | undefined

    const clear = () => {
        if (timer === undefined) return
        clearTimeout(timer)
        timer = undefined
    }

    const stop = () => {
        live = false
        epoch += 1
        clear()
    }

    const later = (ms: number) => {
        clear()
        if (!live) return
        timer = setTimeout(() => {
            timer = undefined
            void cycle()
        }, ms)
    }

    const cycle = async () => {
        if (!live || busy) return
        busy = true
        const ticket = epoch
        try {
            const history = await request<History>('history', { thread, delegated: true })
            if (!live || ticket !== epoch) return
            if (!sameThread(history, thread)) {
                stop()
                onError(delegatedWatchUnavailable, false)
                return
            }
            failures = 0
            onHistory(history)
            later(delegatedWatchRefreshMs)
        } catch (error) {
            if (!live || ticket !== epoch) return
            if (accessLost(error)) {
                stop()
                onError(delegatedWatchUnavailable, false)
                return
            }
            if (transient(error) && failures < retryDelaysMs.length) {
                const wait = retryDelaysMs[failures]
                failures += 1
                onError(delegatedWatchFailed, true)
                later(wait)
                return
            }
            stop()
            onError(delegatedWatchFailed, transient(error))
        } finally {
            busy = false
        }
    }

    if (!thread) {
        live = false
        onError(delegatedWatchUnavailable, false)
        return () => {}
    }
    void cycle()
    return stop
}

function sameThread(history: History, thread: string): boolean {
    return !!history && typeof history === 'object' && history.summary?.id === thread &&
        history.summary.isMain !== true && Array.isArray(history.messages)
}

function accessLost(error: unknown): boolean {
    if (error instanceof ApiError && (error.status === 401 || error.status === 403 || error.status === 404)) {
        return true
    }
    return error instanceof Error && lostScope.has(error.message)
}

function transient(error: unknown): boolean {
    if (isRetryable(error)) return true
    if (error instanceof ApiError && error.status === 0) return true
    return error instanceof Error && (
        error.message === 'Couldn’t connect. Try again.' ||
        error.message === 'The request ran out of time.'
    )
}
