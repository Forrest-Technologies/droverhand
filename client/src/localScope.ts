import type { SecretStore } from './session.ts'

/** One device-local value. The kind is a token, so a sibling can keep its own without sharing a path. */
export type LocalScope = { origin: string; userId: string; spaceId: string; threadId: string }

const prefix = 'drover.local.v1'
const kindPattern = /^[a-z][a-z0-9-]{0,30}$/

export function localKey(scope: LocalScope, kind: string): string {
    if (!kindPattern.test(kind)) throw new Error('The saved item could not be read.')
    return `${ownedPrefix(scope.origin, scope.userId)}${segment(scope.spaceId, 'Choose an account and a space first.')}:${segment(scope.threadId, 'Choose a conversation first.')}:${kind}`
}

export function createLocalStore(store?: SecretStore) {
    const memory = new Map<string, string>()
    const indexes = new Map<string, Set<string>>()
    let epoch = 0

    function stamp(): number {
        return epoch
    }

    async function read(scope: LocalScope, kind: string, expected = epoch): Promise<string | null> {
        if (expected !== epoch) return null
        const stamp = expected
        const key = localKey(scope, kind)
        const cached = memory.get(key)
        if (cached !== undefined) return stamp === epoch ? cached : null
        const value = await stored(key)
        if (stamp !== epoch) return null
        if (value !== null) memory.set(key, value)
        return value
    }

    async function write(scope: LocalScope, kind: string, text: string, expected = epoch): Promise<void> {
        if (expected !== epoch) return
        const stamp = expected
        const key = localKey(scope, kind)
        if (text.length === 0) {
            memory.delete(key)
            await discard(key)
            if (stamp !== epoch) return
            const keys = await keysFor(scope.origin, scope.userId)
            keys.delete(key)
            await saveIndex(scope.origin, scope.userId, keys, stamp)
            return
        }
        await persist(key, text)
        if (stamp !== epoch) {
            await discard(key).catch(() => {})
            return
        }
        const keys = await keysFor(scope.origin, scope.userId)
        if (stamp !== epoch) {
            await discard(key).catch(() => {})
            return
        }
        memory.set(key, text)
        keys.add(key)
        await saveIndex(scope.origin, scope.userId, keys, stamp)
        if (stamp !== epoch) {
            memory.delete(key)
            await discard(key).catch(() => {})
        }
    }

    async function forget(origin: string, userId: string): Promise<void> {
        if (!origin || !userId) return
        epoch += 1
        const id = indexId(origin, userId)
        const cached = indexes.get(id)
        indexes.delete(id)
        const listed = cached ? [...cached] : parseKeys(await storedQuiet(id), origin, userId)
        for (const key of listed) memory.delete(key)
        if (!store) return
        await store.remove(id).catch(() => {})
        await Promise.all(listed.map((key) => store.remove(key).catch(() => {})))
    }

    async function keysFor(origin: string, userId: string): Promise<Set<string>> {
        const stamp = epoch
        const id = indexId(origin, userId)
        const cached = indexes.get(id)
        if (cached) return cached
        const keys = new Set(parseKeys(await stored(id), origin, userId))
        if (stamp !== epoch) return keys
        indexes.set(id, keys)
        return keys
    }

    async function saveIndex(origin: string, userId: string, keys: Set<string>, stamp: number) {
        if (stamp !== epoch) return
        const id = indexId(origin, userId)
        const payload = JSON.stringify([...keys])
        if (!store) {
            indexes.set(id, keys)
            return
        }
        try {
            await store.set(id, payload)
        } catch {
            throw new Error('The device could not save the draft.')
        }
        if (stamp !== epoch) return
        indexes.set(id, keys)
    }

    async function stored(key: string): Promise<string | null> {
        if (!store) return null
        try {
            return await store.get(key)
        } catch {
            throw new Error('The device could not read the saved draft.')
        }
    }

    async function storedQuiet(key: string): Promise<string | null> {
        if (!store) return null
        try {
            return await store.get(key)
        } catch {
            return null
        }
    }

    async function persist(key: string, value: string) {
        if (!store) return
        try {
            await store.set(key, value)
        } catch {
            throw new Error('The device could not save the draft.')
        }
    }

    async function discard(key: string) {
        if (!store) return
        try {
            await store.remove(key)
        } catch {
            throw new Error('The device could not save the draft.')
        }
    }

    return { read, write, forget, stamp }
}

function ownedPrefix(origin: string, userId: string): string {
    return `${prefix}:${segment(origin, 'Choose a server first.')}:${segment(userId, 'Choose an account and a space first.')}:`
}

function indexId(origin: string, userId: string): string {
    return `${ownedPrefix(origin, userId)}index`
}

function parseKeys(raw: string | null, origin: string, userId: string): string[] {
    if (!raw) return []
    try {
        const parsed = JSON.parse(raw) as unknown
        if (!Array.isArray(parsed)) return []
        const owned = ownedPrefix(origin, userId)
        return parsed.filter((item): item is string => typeof item === 'string' && item.startsWith(owned))
    } catch {
        return []
    }
}

function segment(value: string, missing: string): string {
    if (typeof value !== 'string' || value.length === 0) throw new Error(missing)
    return encodeURIComponent(value)
}
