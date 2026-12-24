// Loads a bot definition for memory and compaction edits, then saves through the definition path
// so stale checks, locks, note limits, and unedited fields stay in force.

import { loadSpaceLocks } from './botEditorHandlers.ts'
import {
    type DefinitionEdits,
    type Draft,
    DefinitionProblem,
    draftFrom,
    previewDefinition,
    readBotDetail,
    readLocks,
    toCrewDefinition,
} from './botDefinition.ts'
import { loadBotDefinition, saveBotDefinition, type ScopedHttp } from './botDefinitionHandlers.ts'
import {
    type MemoryContext,
    type MemoryEdit,
    type MemoryProjection,
    memoryEditsFrom,
    memorySaveProblem,
    mergeMemoryEdits,
    projectMemory,
} from './botMemory.ts'

export type BotMemoryView = {
    draft: Draft
    projection: MemoryProjection
    definition: ReturnType<typeof toCrewDefinition>
}

export async function loadBotMemory(http: ScopedHttp, botId: string, locks?: Draft['locks']): Promise<BotMemoryView> {
    const resolved = locks ?? (await loadSpaceLocks(http))
    const draft = await loadBotDefinition(http, botId, resolved)
    return viewOf(draft)
}

export async function saveBotMemory(
    http: ScopedHttp,
    draft: Draft,
    edit?: MemoryEdit | DefinitionEdits,
): Promise<BotMemoryView> {
    const incoming = edit == null ? {} : isMemoryEdit(edit) ? memoryEditsFrom(edit) : edit
    const edits = mergeMemoryEdits(draft.edits, incoming)
    const problem = memorySaveProblem(draft.saved, edits, draft.locks)
    if (problem) throw new DefinitionProblem(problem)
    const saved = await saveBotDefinition(http, { ...draft, edits })
    return viewOf(saved)
}

export function projectMemoryDraft(draft: Draft, context: MemoryContext = {}): MemoryProjection {
    return projectMemory(previewDefinition(draft.saved, draft.edits), { ...context, locks: context.locks ?? draft.locks })
}

export async function handleBotMemoryDefinition(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'definition') {
        const locks = readLocks(args.locks) ?? (await loadSpaceLocks(http))
        return (await loadBotMemory(http, required(args, 'bot'), locks)).definition
    }
    if (action === 'updateBot') {
        const botId = required(args, 'bot')
        const locks = readLocks(args.locks) ?? (await loadSpaceLocks(http))
        const incoming = isRecord(args.edits) ? (args.edits as DefinitionEdits) : memoryEditsFrom(args as MemoryEdit)
        if (args.saved) {
            const saved = readBotDetail(args.saved)
            if (saved.id !== botId) throw new DefinitionProblem('The draft belongs to another bot.')
            return (await saveBotMemory(http, { saved, baseline: '', edits: incoming, locks })).definition
        }
        const current = await loadBotMemory(http, botId, locks)
        return (await saveBotMemory(http, { ...current.draft, edits: incoming })).definition
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function viewOf(draft: Draft): BotMemoryView {
    return {
        draft,
        projection: projectMemoryDraft(draft),
        definition: toCrewDefinition(draft),
    }
}

function isMemoryEdit(edit: MemoryEdit | DefinitionEdits): edit is MemoryEdit {
    return (
        'memoryEnabled' in edit ||
        'enabled' in edit ||
        'compaction' in edit ||
        'compactAt' in edit ||
        'compactAtTokens' in edit ||
        'compactAtPercent' in edit ||
        'keepRecentMessages' in edit ||
        'maxNoteCharacters' in edit ||
        'maxNotesCharacters' in edit ||
        'maxSearchResults' in edit ||
        'maxSearchCharacters' in edit ||
        'skillReviewMinutes' in edit ||
        'skillReviewTurns' in edit ||
        'useDefaultStart' in edit ||
        'useDefaultKeepRecent' in edit ||
        'useDefaultNoteLimits' in edit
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
