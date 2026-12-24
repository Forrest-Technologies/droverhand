import { useEffect, useRef, useState } from 'react'
import type { Request } from './client'
import type { Dream } from './dreams'

export type Dreams = ReturnType<typeof useDreams>

/** What the bot tidied overnight, for its main conversation. It holds the open card too, so a trip to
 * another page of the conversation keeps it open. */
export function useDreams(request: Request, bot: string | undefined, change: { history: boolean }) {
    const [found, set] = useState<Dream[]>([])
    const [failed, fail] = useState(false)
    const [open, show] = useState<string>()
    const waited = useRef(new Set<string>()).current
    const turn = useRef(0)
    const heard = useRef<object>(undefined)

    async function read() {
        if (!bot) return
        const mine = ++turn.current
        try {
            const dreams = await request<Dream[]>('dreams', { bot })
            if (mine !== turn.current) return
            for (const { id, status } of dreams) if (status === 'waiting') waited.add(id)
            set(dreams)
            fail(false)
            return dreams
        } catch (error) {
            // A server without them has none to show.
            if (mine === turn.current) fail((error as { status?: number }).status !== 404)
        }
    }
    useEffect(() => {
        const first = !heard.current
        if (first || heard.current !== change && change.history) void read()
        heard.current = change
    }, [change])
    useEffect(() => () => { turn.current++ }, [])

    async function send(action: 'answerDream' | 'undoDream', dream: Dream, args: object = {}) {
        try {
            const next = await request<Dream>(action, { dream: dream.id, ...args })
            turn.current++
            set(held => held.map(row => row.id === dream.id ? next : row))
        } catch (error) {
            // A refusal can mean that it was answered on another device, or that the entries moved on.
            const dreams = await read()
            const now = dreams?.find(row => row.id === dream.id)
            if (!now || now.status === dream.status) throw error
        }
    }
    return {
        // One that closed before this visit has nothing left to say.
        shown: found.filter(({ id, status }) => status !== 'closed' || waited.has(id)),
        failed, retry: read, open, show, send,
    }
}
