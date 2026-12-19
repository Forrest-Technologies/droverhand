// Contract v1 account output style, projected for Preferences. The style belongs to the signed-in person
// in every space. Presets and the field limit match the native style editor; they are not on the wire.

import { DefinitionProblem } from './botDefinition.ts'
import { outputStyleLimit } from './spaceInstructions.ts'

export { outputStyleLimit }

export const outputStylePresets = [
    {
        name: 'Brief',
        text: 'Keep answers short. Lead with the answer, then only the detail that changes what I do next. No filler, no restating my question.',
    },
    {
        name: 'Plain language',
        text: 'Use plain, everyday words and short sentences. Explain any technical term the first time you use it.',
    },
    {
        name: 'Step by step',
        text: 'When I need to do something, give numbered steps, one action per step, in the order I do them. Say what I should see after each step.',
    },
] as const

export type AccountStyle = {
    style: string
    presets: { name: string; text: string }[]
    limit: number
}

export function readReplyStyle(value: unknown): AccountStyle {
    const record = objectOf(value, 'reply style')
    if (typeof record.text !== 'string') throw unreadable('text')
    return {
        style: record.text,
        presets: outputStylePresets.map((preset) => ({ name: preset.name, text: preset.text })),
        limit: outputStyleLimit,
    }
}

export function styleOf(args: Record<string, unknown>): string {
    if (typeof args.style !== 'string') throw new DefinitionProblem('Write a reply style, or leave it blank to follow each space.')
    return args.style
}

export function previousStyleOf(args: Record<string, unknown>): string | undefined {
    if (!('previous' in args) || args.previous === undefined) return undefined
    if (typeof args.previous !== 'string') throw new DefinitionProblem('The reply style draft could not be read.')
    return args.previous
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
