import { useEffect, useEffectEvent, useState } from 'react'

type State<T> = { key: string; value?: T; problem?: unknown; answered?: string }

/**
 * What the server answered for one key. A newer `revision` asks again and keeps the last answer on the
 * screen meanwhile, also when the second question fails. An answer for an earlier key is dropped.
 */
export function useLoaded<T>(key: string | undefined, load: () => Promise<T>, revision = 0) {
    const [state, set] = useState<State<T>>()
    const [attempt, again] = useState(0)
    const question = revision + '/' + attempt
    const read = useEffectEvent(load)
    useEffect(() => {
        if (!key) return
        let active = true
        set(last => last?.key === key ? { key, value: last.value } : { key })
        read().then(value => { if (active) set({ key, value, answered: question }) }, (problem: unknown) => {
            if (active) set(last => ({ key, value: last?.key === key ? last.value : undefined, problem, answered: question }))
        })
        return () => { active = false }
    }, [key, question])
    const current = state?.key === key ? state : undefined
    return {
        value: current?.value,
        problem: current?.problem,
        waiting: !!key && current?.answered !== question,
        retry: () => again(count => count + 1),
    }
}
