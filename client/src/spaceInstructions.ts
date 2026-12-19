// Contract v1 space instructions, read and written for the Preferences editor and the bot editor preview.
// Members read the blocks; owners and admins change them. A null request part keeps the stored value.
// Limits match FieldLimits.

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

export type InstructionEdits = {
    defaultStyle?: string
    blocks?: Block[]
}

export type InstructionWrite = {
    blocks: ReturnType<typeof wireBlock>[] | null
    defaultStyle: string | null
}

export class StaleInstructions extends Error {
    constructor() {
        super('Someone else changed these instructions while you were editing. Reload them and try again.')
        this.name = 'StaleInstructions'
    }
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

export function previousRulesOf(args: Record<string, unknown>): Rules | undefined {
    if (!('previous' in args) || args.previous === undefined) return undefined
    return readRules(args.previous, 'previous instructions')
}

export function editsOf(args: Record<string, unknown>): InstructionEdits {
    if (!args.edits || typeof args.edits !== 'object' || Array.isArray(args.edits)) {
        throw new DefinitionProblem('The instruction edits could not be read.')
    }
    const record = args.edits as Record<string, unknown>
    const edits: InstructionEdits = {}
    if ('defaultStyle' in record) {
        if (typeof record.defaultStyle !== 'string') throw new DefinitionProblem('The default style could not be read.')
        edits.defaultStyle = record.defaultStyle
    }
    if ('blocks' in record) {
        if (!Array.isArray(record.blocks)) throw new DefinitionProblem('The instruction blocks could not be read.')
        edits.blocks = record.blocks.map(readBlock)
    }
    return edits
}

export function staleInstructionSave(current: Rules, previous: Rules | undefined, edits: InstructionEdits): boolean {
    if (!previous) return false
    if (edits.defaultStyle !== undefined && previous.defaultStyle !== current.defaultStyle && edits.defaultStyle !== current.defaultStyle) {
        return true
    }
    if (edits.blocks !== undefined && !sameBlocks(previous.blocks, current.blocks) && !sameBlocks(edits.blocks, current.blocks)) {
        return true
    }
    return false
}

export function instructionWrite(current: Rules, edits: InstructionEdits): InstructionWrite | null {
    const styleChanged = edits.defaultStyle !== undefined && edits.defaultStyle !== current.defaultStyle
    const blocksChanged = edits.blocks !== undefined && !sameBlocks(edits.blocks, current.blocks)
    if (!styleChanged && !blocksChanged) return null
    return {
        blocks: blocksChanged && edits.blocks ? edits.blocks.map(wireBlock) : null,
        defaultStyle: styleChanged && edits.defaultStyle !== undefined ? edits.defaultStyle : null,
    }
}

function readRules(value: unknown, field: string): Rules {
    const record = objectOf(value, field)
    if (typeof record.defaultStyle !== 'string') throw unreadable('defaultStyle')
    if (!Array.isArray(record.blocks)) throw unreadable('blocks')
    return {
        defaultStyle: record.defaultStyle,
        blocks: record.blocks.map(readBlock),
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

function wireBlock(block: Block) {
    return {
        id: block.id,
        name: block.name,
        text: block.text,
        enabled: block.enabled,
    }
}

function sameBlocks(left: Block[], right: Block[]): boolean {
    return (
        left.length === right.length &&
        left.every((entry, index) => {
            const value = right[index]
            return (
                entry.id === value.id &&
                entry.name === value.name &&
                entry.text === value.text &&
                entry.enabled === value.enabled
            )
        })
    )
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
