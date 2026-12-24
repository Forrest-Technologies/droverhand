// A bot proposes a skill, in a call that waits for an answer or in a review once a conversation goes
// quiet. A person approves the exact words. Everything a bot wrote is shown as text.

import { decode, record, validId } from './agentCards.ts'
import type { Message } from './client.ts'
import type { SkillFields } from './skills.ts'

export type ProposalKind = 'new' | 'change'
export type SkillProposal = {
    toolCallId: string
    kind: ProposalKind
    state: 'waiting' | 'saved' | 'declined' | 'closed'
    canSave: boolean
    skillId: string | null
    /** The words proposed, and once saved the words that were saved. */
    values: SkillFields
    /** The skill as it is now, for a change that waits. */
    before: SkillFields | null
}

/** What a review of a quiet conversation proposed. A problem has no words to save. */
export type SkillFix = {
    id: string
    kind: ProposalKind | 'problem'
    status: 'waiting' | 'applied' | 'discarded' | 'undone' | 'closed'
    line: string
    skillId: string | null
    values: SkillFields | null
    before: SkillFields | null
    messageIds: string[]
    canDecide: boolean
    canUndo: boolean
    createdAt: string
}

/** A proposal that was answered, as the conversation keeps it. */
export type SkillAnswer = { toolCallId: string; saved: boolean; name: string; skillId?: string }

export const fieldLabels: Record<keyof SkillFields, string> = {
    name: 'Name', description: 'When to use it', steps: 'Steps',
}
/** Corrects the most likely wrong belief about what saving does. */
export const referenceLine = 'A skill is kept as reference material. It gives the bot no new tool.'
export const cannotSave = 'An owner or admin of this space can save this.'

const proposals = new Set(['skill.propose', 'skill.propose_change'])

/** A stored call can have the catalog's name or the one the model was given. */
export function proposesSkill(toolName: string) {
    return proposals.has(toolName.replace('skill_', 'skill.'))
}

/** The words on the card for each kind. */
export function cardWords(kind: ProposalKind) {
    return kind === 'new' ? { title: 'Save this as a skill?', save: 'Save skill' }
        : { title: 'Change this skill?', save: 'Change skill' }
}

export function closedLine(kind: SkillFix['kind']) {
    return kind === 'new' ? 'The bot changed since, so this proposal is closed.'
        : 'The skill or the bot changed since, so this proposal is closed.'
}

/** What a review's proposal came to. Nothing while it waits. */
export function outcome({ status, kind }: SkillFix) {
    switch (status) {
        case 'applied': return kind === 'new' ? 'Skill saved' : 'Skill changed'
        case 'discarded': return 'Discarded'
        case 'undone': return 'Change undone'
        case 'closed': return closedLine(kind)
    }
}

/** Keeps an answered proposal on its message in place of the tool's name. One that was refused before
 * anyone was asked keeps the name. */
export function attachSkillAnswers(messages: Message[], raw: unknown[]) {
    const results = new Map<string, { run?: string; part: Record<string, unknown> }>()
    raw.forEach((row, index) => {
        const { role, runId: run, withheld } = messages[index]
        if (withheld || role !== 'tool') return
        for (const part of partsOf(row))
            if (part.kind === 'tool_result' && validId(part.toolCallId)) results.set(part.toolCallId, { run, part })
    })
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'assistant') return
        for (const { kind, toolName, toolCallId, arguments: given } of partsOf(row)) {
            if (kind !== 'tool_call' || typeof toolName !== 'string' || !proposesSkill(toolName) || !validId(toolCallId)) continue
            const result = results.get(toolCallId)
            const answer = result?.run === message.runId && answerOf(toolCallId, given, result?.part)
            if (!answer) continue
            message.skillAnswers = [...message.skillAnswers ?? [], answer]
            message.tools.splice(message.tools.indexOf(toolName), 1)
        }
    })
}

const declined = 'The person declined this call.'

function answerOf(toolCallId: string, given: unknown, part?: Record<string, unknown>): SkillAnswer | undefined {
    const result = record(decode(part?.result))
    if (result.saved === true && validId(result.skill_id) && typeof result.name === 'string')
        return { toolCallId, saved: true, name: result.name, skillId: result.skill_id }
    const { name } = record(decode(given))
    if (result.error === declined && typeof name === 'string') return { toolCallId, saved: false, name }
}

function partsOf(row: unknown) {
    const { parts } = record(row)
    return Array.isArray(parts) ? parts.map(record) : []
}

type Place = { id: string; createdAt: string }

/** Puts each proposal below the last message that came before it. One that waits is never left out of
 * the newest page, even when its place is further back. */
export function placeFixes<Fix extends Pick<SkillFix, 'createdAt' | 'status'> & { messageIds?: string[] }>(
    fixes: Fix[], rows: Place[], newest: boolean) {
    const after = new Map<string, Fix[]>()
    const end: Fix[] = []
    const held = new Set(rows.map(row => row.id))
    for (const fix of fixes) {
        const at = Date.parse(fix.createdAt)
        const row = rows.filter(row => Date.parse(row.createdAt) <= at).at(-1)
        // An earlier page ends before the next one starts, so its last message is not proof of the place.
        const here = row && (newest || row !== rows.at(-1) || fix.messageIds?.some(id => held.has(id)))
        if (here) after.set(row.id, [...after.get(row.id) ?? [], fix])
        else if (newest && fix.status === 'waiting') end.push(fix)
    }
    return { after, end }
}
