// Loads a bot definition with the space run-limit ceilings, then saves build and run limits through
// the definition path so stale checks, locks, judged checks, and unedited fields stay in force.

import { loadSpaceLocks } from './botEditorHandlers.ts'
import {
    type DefinitionEdits,
    type Draft,
    type RunLimitCeilings,
    DefinitionProblem,
    draftFrom,
    previewDefinition,
    readBotDetail,
    readLocks,
    toCrewDefinition,
} from './botDefinition.ts'
import { loadBotDefinition, loadRunLimitCeilings, saveBotDefinition, type ScopedHttp } from './botDefinitionHandlers.ts'
import {
    type LimitsContext,
    type LimitsEdit,
    type LimitsProjection,
    limitsEditsFrom,
    limitsSaveProblem,
    mergeLimitsEdits,
    projectLimits,
} from './botLimits.ts'

export type BotLimitsView = {
    draft: Draft
    projection: LimitsProjection
    definition: ReturnType<typeof toCrewDefinition>
    ceilings: RunLimitCeilings | undefined
}

export { loadRunLimitCeilings }

export async function loadBotLimits(http: ScopedHttp, botId: string, locks?: Draft['locks']): Promise<BotLimitsView> {
    const resolved = locks ?? (await loadSpaceLocks(http))
    const loaded = await loadBotDefinition(http, botId, resolved)
    const ceilings = await loadRunLimitCeilings(http, botId)
    const draft = { ...loaded, runCeilings: ceilings }
    return viewOf(draft)
}

export async function saveBotLimits(
    http: ScopedHttp,
    draft: Draft,
    edit?: LimitsEdit | DefinitionEdits,
): Promise<BotLimitsView> {
    const incoming = edit == null ? {} : isLimitsEdit(edit) ? limitsEditsFrom(edit) : edit
    const edits = mergeLimitsEdits(draft.edits, incoming)
    const ceilings = draft.runCeilings ?? (await loadRunLimitCeilings(http, draft.saved.id))
    const problem = limitsSaveProblem(draft.saved, edits, { locks: draft.locks, ceilings })
    if (problem) throw new DefinitionProblem(problem)
    const saved = await saveBotDefinition(http, { ...draft, edits, runCeilings: ceilings })
    return viewOf({ ...saved, runCeilings: ceilings })
}

export function projectLimitsDraft(draft: Draft, context: LimitsContext = {}): LimitsProjection {
    return projectLimits(previewDefinition(draft.saved, draft.edits), {
        ...context,
        locks: context.locks ?? draft.locks,
        ceilings: context.ceilings ?? draft.runCeilings,
    })
}

export async function handleBotLimitsDefinition(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'definition') {
        const locks = readLocks(args.locks) ?? (await loadSpaceLocks(http))
        return (await loadBotLimits(http, required(args, 'bot'), locks)).definition
    }
    if (action === 'updateBot') {
        const botId = required(args, 'bot')
        const locks = readLocks(args.locks) ?? (await loadSpaceLocks(http))
        const incoming = isRecord(args.edits) ? (args.edits as DefinitionEdits) : limitsEditsFrom(args as LimitsEdit)
        if (args.saved) {
            const saved = readBotDetail(args.saved)
            if (saved.id !== botId) throw new DefinitionProblem('The draft belongs to another bot.')
            const ceilings = await loadRunLimitCeilings(http, botId)
            return (await saveBotLimits(http, { saved, baseline: '', edits: incoming, locks, runCeilings: ceilings })).definition
        }
        const current = await loadBotLimits(http, botId, locks)
        return (await saveBotLimits(http, { ...current.draft, edits: incoming })).definition
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function viewOf(draft: Draft): BotLimitsView {
    return {
        draft,
        projection: projectLimitsDraft(draft),
        definition: toCrewDefinition(draft),
        ceilings: draft.runCeilings,
    }
}

function isLimitsEdit(edit: LimitsEdit | DefinitionEdits): edit is LimitsEdit {
    return (
        'maxChildren' in edit ||
        'maxDepthBelow' in edit ||
        'maxSteps' in edit ||
        'maxTokens' in edit ||
        'maxDelegations' in edit ||
        'maxJudgedChecks' in edit ||
        'useDefaultBuildLimits' in edit ||
        'useDefaultRunLimits' in edit
    )
}

function required(args: Record<string, unknown>, name: string): string {
    const value = args[name]
    if (typeof value !== 'string' || !value) throw new Error('Choose a bot first.')
    return value
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}

export { draftFrom }
