// Contract v1 space instructions, read for the Preferences editor and the bot editor preview.
// Members read the blocks; this mapping does not write them. Limits match FieldLimits.

import type { Block, Rules } from './instructions.ts'
import { DefinitionProblem } from './botDefinition.ts'

export const instructionBlockLimit = 20
export const instructionNameLimit = 100
export const instructionTextLimit = 8_000
export const outputStyleLimit = 4_000

export type InstructionPreview = {
    shared: Rules
    blockLimit: number
    nameLimit: number
    textLimit: number
    limit: number
}

export function readInstructionPreview(value: unknown): InstructionPreview {
    const record = objectOf(value, 'instructions')
    if (typeof record.defaultStyle !== 'string') throw unreadable('defaultStyle')
    if (!Array.isArray(record.blocks)) throw unreadable('blocks')
    return {
        shared: {
            defaultStyle: record.defaultStyle,
            blocks: record.blocks.map(readBlock),
        },
        blockLimit: instructionBlockLimit,
        nameLimit: instructionNameLimit,
        textLimit: instructionTextLimit,
        limit: outputStyleLimit,
    }
}

function readBlock(value: unknown): Block {
    const record = objectOf(value, 'instruction')
    if (typeof record.name !== 'string' || typeof record.text !== 'string') throw unreadable('instruction')
    if (typeof record.enabled !== 'boolean') throw unreadable('enabled')
    const id = record.id
    if (id != null && typeof id !== 'string') throw unreadable('id')
    return {
        id: typeof id === 'string' && id ? id : null,
        name: record.name,
        text: record.text,
        enabled: record.enabled,
    }
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
