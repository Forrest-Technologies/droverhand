import React, { useSyncExternalStore } from 'react'
import { timestamp } from './timestamp'
import { T } from './ui'

// Share one clock across visible messages without refreshing the whole conversation.
const listeners = new Set<() => void>()
let timer: ReturnType<typeof setInterval> | undefined

function subscribe(refresh: () => void) {
    listeners.add(refresh)
    if (listeners.size === 1) {
        timer = setInterval(() => listeners.forEach(notify => notify()), 60_000)
    }
    return () => {
        listeners.delete(refresh)
        if (!listeners.size) clearInterval(timer)
    }
}

export function useTimestamp(iso?: string) {
    return useSyncExternalStore(subscribe, () => iso ? timestamp(iso, Date.now()) : '')
}

export function TimestampLabel({ at, prefix = '' }: { at: string; prefix?: string }) {
    const label = useTimestamp(at)
    return label ? <T kind="sub">{prefix}{label}</T> : null
}
