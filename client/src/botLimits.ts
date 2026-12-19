// Contract v1 bot build and run limits: typed draft fields, inherited space ceilings, explicit clears,
// and the judged-check limit a definition save must keep. Screens bind to the projection; save still
// goes through the definition draft so unedited nested fields stay stored.

import {
    type BotDefinition,
    type BuildLimitsEdit,
    type DefinitionEdits,
    type DefinitionLocks,
    type RunLimitCeilings,
    type RunLimitsEdit,
    DefinitionProblem,
    buildLimit,
    noLimit,
    previewDefinition,
} from './botDefinition.ts'

export { noLimit }

export const followsSpaceLabel = "The space's cap"
export const leaveEmptyLabel = "Leave a limit empty to use the space's."
export const noLimitLabel = 'No limit'
export const childrenLabel = 'Bots it may build'
export const depthLabel = 'Levels beneath it'
export const stepsLabel = 'Model calls'
export const tokensLabel = 'Tokens'
export const delegationsLabel = 'Handoffs'
export const judgedChecksLabel = 'Rule checks'

export type LimitField = {
    value: number | null
    text: string
    inherited: boolean
    placeholder: string
    hint: string
    shown: boolean
}

export type LimitsContext = {
    locks?: DefinitionLocks
    ceilings?: RunLimitCeilings
}

export type LimitsProjection = {
    maxChildren: LimitField
    maxDepthBelow: LimitField
    maxSteps: LimitField
    maxTokens: LimitField
    maxDelegations: LimitField
    maxJudgedChecks: LimitField
    locked: boolean
    ceilings: RunLimitCeilings | null
}

export type LimitsEdit = {
    maxChildren?: number | string | null
    maxDepthBelow?: number | string | null
    maxSteps?: number | string | null
    maxTokens?: number | string | null
    maxDelegations?: number | string | null
    maxJudgedChecks?: number | string | null
    useDefaultBuildLimits?: boolean
    useDefaultRunLimits?: boolean
}

export function readRunLimitOptions(value: unknown): RunLimitCeilings {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new DefinitionProblem('The server’s run limits could not be read.')
    }
    const record = value as Record<string, unknown>
    return {
        maxSteps: ceilingOf(record.maxSteps, true),
        maxTokens: ceilingOf(record.maxTokens, false),
        maxDelegations: ceilingOf(record.maxDelegations, false),
        maxJudgedChecks: 'maxJudgedChecks' in record ? ceilingOf(record.maxJudgedChecks, true) : undefined,
    }
}

export function projectLimits(bot: BotDefinition, context: LimitsContext = {}): LimitsProjection {
    const ceilings = context.ceilings ?? null
    const locked = context.locks != null && !context.locks.limitsChangeable
    return {
        maxChildren: buildField(bot.buildLimits.maxChildren, childrenLabel),
        maxDepthBelow: buildField(bot.buildLimits.maxDepthBelow, depthLabel),
        maxSteps: runField(bot.runLimits.maxSteps, ceilings?.maxSteps, stepsHint(ceilings?.maxSteps), lockedCeiling(locked, context.locks?.maxSteps)),
        maxTokens: runField(bot.runLimits.maxTokens, ceilings?.maxTokens, tokensHint(ceilings?.maxTokens), lockedCeiling(locked, context.locks?.maxTokens)),
        maxDelegations: runField(
            bot.runLimits.maxDelegations,
            ceilings?.maxDelegations,
            delegationsHint(ceilings?.maxDelegations),
            lockedCeiling(locked, context.locks?.maxDelegations),
        ),
        maxJudgedChecks: runField(
            bot.runLimits.maxJudgedChecks,
            ceilings?.maxJudgedChecks ?? context.locks?.maxJudgedChecks,
            judgedHint(ceilings?.maxJudgedChecks ?? context.locks?.maxJudgedChecks),
            lockedCeiling(locked, context.locks?.maxJudgedChecks),
        ),
        locked,
        ceilings,
    }
}

export function limitsEditsFrom(edit: LimitsEdit): DefinitionEdits {
    const edits: DefinitionEdits = {}
    const builds: BuildLimitsEdit = {}
    const runs: RunLimitsEdit = {}
    if (edit.useDefaultBuildLimits) {
        builds.maxChildren = null
        builds.maxDepthBelow = null
    }
    if (edit.useDefaultRunLimits) {
        runs.maxSteps = null
        runs.maxTokens = null
        runs.maxDelegations = null
        runs.maxJudgedChecks = null
    }
    if ('maxChildren' in edit) builds.maxChildren = edit.maxChildren ?? null
    if ('maxDepthBelow' in edit) builds.maxDepthBelow = edit.maxDepthBelow ?? null
    if ('maxSteps' in edit) runs.maxSteps = edit.maxSteps ?? null
    if ('maxTokens' in edit) runs.maxTokens = edit.maxTokens ?? null
    if ('maxDelegations' in edit) runs.maxDelegations = edit.maxDelegations ?? null
    if ('maxJudgedChecks' in edit) runs.maxJudgedChecks = edit.maxJudgedChecks ?? null
    if (Object.keys(builds).length > 0) edits.buildLimits = builds
    if (Object.keys(runs).length > 0) edits.runLimits = runs
    return edits
}

export function mergeLimitsEdits(saved: DefinitionEdits, extra: DefinitionEdits): DefinitionEdits {
    return {
        ...saved,
        ...extra,
        buildLimits: extra.buildLimits ? { ...saved.buildLimits, ...extra.buildLimits } : saved.buildLimits,
        runLimits: extra.runLimits ? { ...saved.runLimits, ...extra.runLimits } : saved.runLimits,
    }
}

export function limitsSaveProblem(
    saved: BotDefinition,
    edits: DefinitionEdits,
    context: LimitsContext = {},
): string | null {
    let preview: BotDefinition
    try {
        preview = previewDefinition(saved, edits)
    } catch (error) {
        if (error instanceof DefinitionProblem) return error.message
        throw error
    }
    for (const value of [preview.buildLimits.maxChildren, preview.buildLimits.maxDepthBelow]) {
        if (value !== null && (!Number.isInteger(value) || value < 0 || value > buildLimit)) {
            return `A build limit is a whole number from 0 to ${buildLimit}.`
        }
    }
    if (context.locks && !context.locks.limitsChangeable) {
        const ceilings: [number | null | undefined, number | null, string][] = [
            [context.locks.maxSteps, preview.runLimits.maxSteps, 'model calls'],
            [context.locks.maxTokens, preview.runLimits.maxTokens, 'tokens'],
            [context.locks.maxDelegations, preview.runLimits.maxDelegations, 'handoffs'],
            [context.locks.maxJudgedChecks, preview.runLimits.maxJudgedChecks, 'rule checks'],
        ]
        for (const [ceiling, value, name] of ceilings) {
            if (ceiling != null && value != null && value > ceiling) {
                return `The limit on ${name} cannot be higher than the space default while that default is locked.`
            }
        }
    }
    return null
}

function buildField(value: number | null, label: string): LimitField {
    return {
        value,
        text: value == null ? '' : String(value),
        inherited: value == null,
        placeholder: followsSpaceLabel,
        hint: `${label}. Leave empty to use the space's cap.`,
        shown: true,
    }
}

function runField(
    value: number | null,
    ceiling: number | null | undefined,
    hint: string,
    lockedMost: number | null,
): LimitField {
    const most = lockedMost ?? ceiling
    return {
        value,
        text: value == null ? '' : String(value),
        inherited: value == null,
        placeholder: placeholderOf(most),
        hint,
        shown: true,
    }
}

function lockedCeiling(locked: boolean, ceiling: number | null | undefined): number | null {
    return locked && ceiling != null ? ceiling : null
}

function placeholderOf(most: number | null | undefined): string {
    if (most == null || most === noLimit) return most === noLimit ? noLimitLabel : ''
    return most.toLocaleString('en-US')
}

function stepsHint(most: number | null | undefined): string {
    const what = 'Each time the bot asks its model what to do next.'
    if (most == null) return what
    if (most === noLimit) return `${what} No limit.`
    return `${what} This space allows up to ${most.toLocaleString('en-US')}.`
}

function tokensHint(most: number | null | undefined): string {
    return allowed('What the bot reads and writes, added together.', most)
}

function delegationsHint(most: number | null | undefined): string {
    return allowed('Times the bot hands work to another bot. 0 keeps all work with this bot.', most)
}

function judgedHint(most: number | null | undefined): string {
    return allowed('Times a decision model checks a rule during one piece of work.', most)
}

function allowed(what: string, most: number | null | undefined): string {
    if (most == null) return what
    if (most === noLimit) return `${what} This space sets no limit.`
    return `${what} This space allows up to ${most.toLocaleString('en-US')}.`
}

function ceilingOf(value: unknown, nullable: boolean): number | null {
    if (value == null || value === '') return nullable ? null : noLimit
    const number = typeof value === 'number' ? value : typeof value === 'string' && /^-?\d+$/.test(value.trim()) ? Number(value) : Number.NaN
    if (!Number.isInteger(number)) throw new DefinitionProblem('The server’s run limits could not be read.')
    return number === noLimit ? (nullable ? null : noLimit) : number
}
