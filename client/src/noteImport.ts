// The checklist between a text and the notes kept from it. Nothing is ticked until the person ticks it.

import type { Kept, Proposal } from './sharedMemory.ts'

/** `fits` is the server's answer and holds until the text is changed here. */
export type Candidate = { id: number; text: string; chosen: boolean; fits?: boolean; reason?: string }

export function candidatesOf(proposal: Proposal): Candidate[] {
    return proposal.candidates.map((item, id) => ({ id, text: item.text, chosen: false, fits: item.fits }))
}

// The server keeps a note as one line, so what it counts is the text with its white space closed up.
export function noteLength(text: string): number {
    return text.trim().replace(/\s+/g, ' ').length
}

/** What is wrong with a candidate, or empty when it can be ticked. */
export function tooLong(candidate: Candidate, limit?: number): string {
    if (limit !== undefined) {
        const over = noteLength(candidate.text) - limit
        return over > 0 ? `Too long by ${over.toLocaleString()} ${over === 1 ? 'character' : 'characters'}.` : ''
    }
    return candidate.fits === false ? 'Too long for one note.' : ''
}

export function canChoose(candidate: Candidate, limit?: number): boolean {
    return !!candidate.text.trim() && !tooLong(candidate, limit)
}

export function choose(candidates: Candidate[], id: number, chosen: boolean, limit?: number): Candidate[] {
    return candidates.map(item => item.id === id ? { ...item, chosen: chosen && canChoose(item, limit) } : item)
}

export function chooseAll(candidates: Candidate[], chosen: boolean, limit?: number): Candidate[] {
    return candidates.map(item => ({ ...item, chosen: chosen && canChoose(item, limit) }))
}

export function rewrite(candidates: Candidate[], id: number, text: string, limit?: number): Candidate[] {
    return candidates.map(item => {
        if (item.id !== id || item.text === text) return item
        const next: Candidate = { id, text, chosen: item.chosen }
        return { ...next, chosen: item.chosen && canChoose(next, limit) }
    })
}

export function chosenLine(candidates: Candidate[], room: number): string {
    const chosen = candidates.filter(item => item.chosen)
    return `${count(chosen.length)} chosen, ${count(charactersOf(chosen))} of ${count(room)} characters`
}

export function charactersOf(candidates: Candidate[]): number {
    return candidates.reduce((sum, item) => sum + (item.chosen ? noteLength(item.text) : 0), 0)
}

/** After saving, what was kept leaves the list. What was refused stays with the server's reason, not ticked. */
export function afterSaving(candidates: Candidate[], kept: Kept): Candidate[] {
    const refused = kept.refused.map(item => ({ ...item, text: closed(item.text) }))
    return candidates.flatMap(item => {
        if (!item.chosen) return [item]
        const at = refused.findIndex(other => other.text === closed(item.text))
        if (at < 0) return []
        const [{ reason }] = refused.splice(at, 1)
        return [{ ...item, chosen: false, reason }]
    })
}

export function savedLine(kept: Kept): string {
    const saved = `${count(kept.saved.length)} saved.`
    return kept.refused.length ? `${saved} ${count(kept.refused.length)} did not fit.` : saved
}

function closed(text: string): string {
    return text.trim().replace(/\s+/g, ' ')
}

function count(value: number): string {
    return value.toLocaleString()
}
