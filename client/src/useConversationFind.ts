import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { createConversationFind, type FindView } from './conversationFind'

type Shown = Pick<FindView, 'open' | 'matches' | 'index' | 'landing'>
export type FindStore = ReturnType<typeof createStore>

/** One conversation's find. Typing redraws the bar. Only `shown` redraws the conversation. */
export function useConversationFind(bot: string) {
    const name = useRef(bot)
    useLayoutEffect(() => { name.current = bot }, [bot])
    const [store] = useState(() => createStore(() => name.current))
    useEffect(() => () => store.find.reset(), [store])
    const shown = useSyncExternalStore(store.subscribe, () => store.shown, () => store.shown)
    return { store, find: store.find, shown }
}

export const useFindView = (store: FindStore) =>
    useSyncExternalStore(store.subscribe, () => store.find.view, () => store.find.view)

function createStore(bot: () => string) {
    const listeners = new Set<() => void>()
    let shown: Shown = { open: false, matches: [], index: -1, landing: 0 }
    const find = createConversationFind({
        bot,
        now: Date.now,
        later: (run, delay) => {
            const timer = setTimeout(run, delay)
            return () => clearTimeout(timer)
        },
        changed: ({ open, matches, index, landing }) => {
            if (open !== shown.open || matches !== shown.matches || index !== shown.index || landing !== shown.landing)
                shown = { open, matches, index, landing }
            for (const listener of listeners) listener()
        },
    })
    return {
        find,
        get shown() { return shown },
        subscribe(listener: () => void) {
            listeners.add(listener)
            return () => { listeners.delete(listener) }
        },
    }
}
