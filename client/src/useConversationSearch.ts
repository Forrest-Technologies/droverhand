import { useEffect, useMemo, useSyncExternalStore } from 'react'
import type { Request } from './client'
import { createConversationSearch } from './conversationSearch'

export type SearchStore = ReturnType<typeof createStore>

/** The search of one person in one space. A new space or account starts with an empty one. */
export function useConversationSearch(request: Request) {
    const store = useMemo(() => createStore(request), [request])
    useEffect(() => () => store.search.reset(), [store])
    return store
}

export const useSearchView = (store: SearchStore) =>
    useSyncExternalStore(store.subscribe, () => store.search.view, () => store.search.view)

function createStore(request: Request) {
    const listeners = new Set<() => void>()
    const search = createConversationSearch({
        request,
        now: Date.now,
        later: (run, delay) => {
            const timer = setTimeout(run, delay)
            return () => clearTimeout(timer)
        },
        changed: () => {
            for (const listener of listeners) listener()
        },
    })
    return {
        search,
        subscribe(listener: () => void) {
            listeners.add(listener)
            return () => { listeners.delete(listener) }
        },
    }
}
