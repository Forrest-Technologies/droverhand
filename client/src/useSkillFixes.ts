import { useEffect, useRef, useState } from 'react'
import type { Request } from './client'
import type { SkillFix } from './skillProposals'
import type { SkillFields } from './skills'

export type SkillFixes = ReturnType<typeof useSkillFixes>

/** What reviews of this conversation proposed. It holds the open card too, so a trip to another page of
 * the conversation loses nothing. */
export function useSkillFixes(request: Request, thread: string, change: { history: boolean }, running: boolean) {
    const [found, set] = useState<SkillFix[]>([])
    const [failed, fail] = useState(false)
    const [open, show] = useState<string>()
    const drafts = useRef(new Map<string, SkillFields>()).current
    const waited = useRef(new Set<string>()).current
    const turn = useRef(0)
    const heard = useRef<object>(undefined)
    const stale = useRef(true)

    async function read() {
        const mine = ++turn.current
        stale.current = false
        try {
            const fixes = await request<SkillFix[]>('skillFixes', { thread })
            if (mine !== turn.current) return
            for (const { id, status } of fixes) if (status === 'waiting') waited.add(id)
            set(fixes)
            fail(false)
            return fixes
        } catch (error) {
            // A conversation or a server without reviews has none to show.
            if (mine === turn.current) fail((error as { status?: number }).status !== 404)
        }
    }
    useEffect(() => {
        if (heard.current !== change && heard.current) stale.current ||= change.history
        heard.current = change
        // A review starts only once the conversation is quiet.
        if (stale.current && !running) void read()
    }, [change, running])
    useEffect(() => () => { turn.current++ }, [])

    async function send(action: 'answerSkillFix' | 'undoSkillFix', fix: SkillFix, args: object = {}) {
        try {
            const next = await request<SkillFix>(action, { fix: fix.id, ...args })
            turn.current++
            set(held => held.map(row => row.id === fix.id ? next : row))
        } catch (error) {
            // A refusal can mean that it was answered on another device, or that the skill moved on.
            const now = (await read())?.find(row => row.id === fix.id)
            if (!now || now.status === fix.status) throw error
        }
        drafts.delete(fix.id)
    }
    return {
        // One that closed before this visit has nothing left to say.
        shown: found.filter(({ id, status }) => status !== 'closed' || waited.has(id)),
        failed, retry: read, open, show, drafts, send,
    }
}
