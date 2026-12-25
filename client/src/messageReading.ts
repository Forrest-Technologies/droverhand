import type { Message } from './client'

// The plain transport has no formatted blocks. Interpret only paired strong
// markers, leaving escaped markers, code and incomplete streaming text intact.
export function strongText(text: string) {
    const runs: { text: string; strong: boolean }[] = []
    let start = 0
    let opening = -1
    let code = 0
    for (let at = 0; at < text.length; at++) {
        if (text[at] === '\\' && !code) {
            at++
            continue
        }
        if (text[at] === '`') {
            let ticks = 1
            while (text[at + ticks] === '`') ticks++
            if (!code || ticks === code) code = code ? 0 : ticks
            opening = -1
            at += ticks - 1
            continue
        }
        if (code) continue
        if (text[at] === '\n' && text[at + 1] === '\n') opening = -1
        if (!text.startsWith('**', at) || text[at - 1] === '*' || text[at + 2] === '*') continue
        if (opening >= 0 && !/\s/.test(text[at - 1])) {
            if (start < opening) runs.push({ text: text.slice(start, opening), strong: false })
            runs.push({ text: text.slice(opening + 2, at), strong: true })
            start = at + 2
            opening = -1
        } else if (text[at + 2] && !/\s/.test(text[at + 2])) opening = at
        at++
    }
    if (start < text.length) runs.push({ text: text.slice(start), strong: false })
    return runs
}

// Only summarize text already visible in the active conversation. Bound the
// work even when the final message is a long document.
export function messagePreview(last?: Message) {
    if (!last || last.pending || last.withheld || (last.role !== 'user' && last.role !== 'assistant')) return
    const text = last.text.slice(0, 240)
    const plain = last.role === 'user' ? text : strongText(text).map(part => part.text).join('')
    return plain.trim().replace(/\s+/g, ' ').slice(0, 80)
}

function toolsOnly(m: Message, active?: string) {
    return m.role === 'assistant' && m.runId && m.runId !== active && m.tools.length &&
        !m.pending && !m.withheld && !m.text && !m.files.length && !m.quote && !m.links?.length &&
        !m.reactions?.length && !m.cards?.length && !m.handoffs?.length && !m.lookups?.length && !m.outreach && !m.suggestion &&
        !m.chatNotes?.length && !m.skillAnswers?.length && !m.connectOffers?.length && !m.proposals?.length
}

// Only adjacent history rows from the same run share a disclosure. Keep each
// original message for its own time, actions and ordered calls (including repeats).
export function toolGroups(visible: Message[], active?: string) {
    const rows: Message[] = []
    const positions: number[] = []
    const groups = new Map<string, Message[]>()
    for (let i = 0; i < visible.length; i++) {
        const first = visible[i]
        rows.push(first)
        positions.push(i)
        if (!toolsOnly(first, active)) continue
        let end = i + 1
        while (end < visible.length && visible[end].runId === first.runId && toolsOnly(visible[end], active) &&
            new Date(first.createdAt).toDateString() === new Date(visible[end].createdAt).toDateString()) end++
        if (end > i + 1 || first.tools.length > 1) groups.set(first.id, visible.slice(i, end))
        i = end - 1
    }
    return { rows, groups, positions }
}
