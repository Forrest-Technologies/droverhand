import {
    type BotDefinition, type DefinitionEdits, type DefinitionLocks, type RunLimitCeilings,
    noLimit, updateRequest, validateDefinition,
} from './botDefinition.ts'
import { memoryEditsFrom, projectMemory, type MemoryEdit, type MemoryContext } from './botMemory.ts'
import { limitsEditsFrom, projectLimits } from './botLimits.ts'

export type Start = 'default' | 'percent' | 'tokens'
export type Fields = {
    compaction?: string
    start?: Start
    compactAtPercent?: string
    compactAtTokens?: string
    keepRecentMessages?: string
    maxNoteCharacters?: string
    maxNotesCharacters?: string
    maxSearchResults?: string
    maxSearchCharacters?: string
    useMemoryService?: boolean
    skillReviewMinutes?: string
    skillReviewTurns?: string
    maxChildren?: string
    maxDepthBelow?: string
    maxSteps?: string
    maxTokens?: string
    maxDelegations?: string
    maxJudgedChecks?: string
}

export const runKeys = ['maxSteps', 'maxTokens', 'maxDelegations', 'maxJudgedChecks'] as const

// Space defaults only constrain an existing bot when locked. A missing options
// response is different from a known, uncapped limit.
function bound(key: keyof RunLimitCeilings, locks?: DefinitionLocks, ceilings?: RunLimitCeilings) {
    const locked = locks && !locks.limitsChangeable ? locks[key] : null
    const cap = ceilings?.[key] === null ? noLimit : ceilings?.[key]
    return locked == null ? cap : Math.min(locked, cap ?? noLimit)
}

export function memoryLimitsDraft(
    saved: BotDefinition,
    fields: Fields,
    context: MemoryContext,
    ceilings?: RunLimitCeilings,
) {
    const { locks } = context
    const baseline = projectMemory(saved, context)
    const start = fields.start ?? (baseline.compactAt.tokens ? 'tokens' : baseline.compactAt.inherited ? 'default' : 'percent')
    const threshold = start === 'tokens'
        ? fields.compactAtTokens ?? baseline.compactAtTokens.text
        : fields.compactAtPercent ?? baseline.compactAtPercent.text
    const {
        compaction, keepRecentMessages, maxNoteCharacters, maxNotesCharacters, maxSearchResults, maxSearchCharacters,
        skillReviewMinutes, skillReviewTurns, useMemoryService, ...limits
    } = fields
    const notes = memoryEditsFrom({
        ...(maxNoteCharacters !== undefined && { maxNoteCharacters }),
        ...(maxNotesCharacters !== undefined && { maxNotesCharacters }),
        ...(maxSearchResults !== undefined && { maxSearchResults }),
        ...(maxSearchCharacters !== undefined && { maxSearchCharacters }),
        ...(skillReviewMinutes !== undefined && { skillReviewMinutes }),
        ...(skillReviewTurns !== undefined && { skillReviewTurns }),
    })
    const historyFields: MemoryEdit = { compaction }
    if (keepRecentMessages !== undefined) historyFields.keepRecentMessages = keepRecentMessages
    if (fields.start !== undefined || fields.compactAtTokens !== undefined || fields.compactAtPercent !== undefined) {
        if (start === 'default') historyFields.useDefaultStart = true
        else if (start === 'tokens') {
            historyFields.compactAt = 'tokens'
            historyFields.compactAtTokens = threshold
        } else historyFields.compactAt = threshold
    }
    const history = memoryEditsFrom(historyFields)
    const { buildLimits, runLimits } = limitsEditsFrom(limits)
    const bounds = {
        maxSteps: bound('maxSteps', locks, ceilings),
        maxTokens: bound('maxTokens', locks, ceilings),
        maxDelegations: bound('maxDelegations', locks, ceilings),
        maxJudgedChecks: bound('maxJudgedChecks', locks, ceilings),
    }
    const effective = {
        maxSteps: bounds.maxSteps ?? null,
        maxTokens: bounds.maxTokens ?? null,
        maxDelegations: bounds.maxDelegations ?? null,
        maxJudgedChecks: bounds.maxJudgedChecks,
    }
    const problems = {
        behavior: notes.memorySettings && (
            [maxNoteCharacters, maxNotesCharacters].some(text => text && (Number(text) < 1 || Number(text) > noLimit))
                ? 'Enter a positive character count or clear the field.'
                : [maxSearchResults, maxSearchCharacters].some(text => text && (Number(text) < 1 || Number(text) > noLimit))
                ? 'Enter a search limit of 1 or more, or clear the field.'
                : validateDefinition(saved, notes)
        ),
        compaction: start !== 'default' && !threshold
            ? 'Enter a threshold or choose Default.'
            : history.memorySettings && validateDefinition(saved, history),
        runs: runLimits && (
            runKeys.some(key => Number(fields[key]) > noLimit && (bounds[key] ?? noLimit) === noLimit)
                ? 'Enter a run limit of 2,147,483,647 or less.'
                : validateDefinition(saved, { runLimits }, undefined, effective)
        ),
        team: buildLimits && validateDefinition(saved, { buildLimits }),
    }
    const needs = (Object.keys(problems) as (keyof typeof problems)[]).find(key => problems[key])
    // Keep invalid text in the inputs. Only project groups that can be parsed.
    const edits: DefinitionEdits = {}
    if (!problems.compaction && history.memorySettings) edits.memorySettings = history.memorySettings
    if (!problems.behavior && notes.memorySettings) edits.memorySettings = { ...edits.memorySettings, ...notes.memorySettings }
    if (useMemoryService !== undefined) edits.memorySettings = { ...edits.memorySettings, useMemoryService }
    if (!problems.runs && runLimits) edits.runLimits = runLimits
    if (!problems.team && buildLimits) edits.buildLimits = buildLimits
    const body = updateRequest(saved, edits)
    const bot = {
        ...saved,
        memorySettings: body.memorySettings ?? saved.memorySettings,
        runLimits: body.runLimits ?? saved.runLimits,
        buildLimits: body.buildLimits ?? saved.buildLimits,
    }
    if (!body.memorySettings) delete edits.memorySettings
    if (!body.runLimits) delete edits.runLimits
    if (!body.buildLimits) delete edits.buildLimits
    return {
        edits, needs, problems, start, threshold, bounds, locks,
        memory: projectMemory(bot, context),
        limits: projectLimits(bot, { ceilings: effective }),
    }
}

export type SettingsDraft = ReturnType<typeof memoryLimitsDraft>
