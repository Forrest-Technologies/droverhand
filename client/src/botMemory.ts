// Contract v1 bot memory and compaction: typed draft fields, inherited defaults, explicit clears,
// and the settings a definition save must keep. Screens bind to the projection; save still goes
// through the definition draft so note limits and unedited nested fields stay stored.

import {
    type BotDefinition,
    type DefinitionEdits,
    type DefinitionLocks,
    type MemorySettings,
    type MemorySettingsEdit,
    DefinitionProblem,
    canonicalCompaction,
    compactionTokens,
    defaultCompactPercent,
    defaultKeepRecentMessages,
    previewDefinition,
} from './botDefinition.ts'

export const compactionStrategies = ['summarization', 'sliding_window'] as const
export type CompactionStrategy = (typeof compactionStrategies)[number]

export const compactPercentPresets = [25, defaultCompactPercent, 75, 90] as const
export const tokensChoice = 'tokens'

export const rememberLabel = 'Remember across conversations'
export const compactionLabel = 'When a conversation grows long'
export const compactAtLabel = 'Start at'
export const compactAtTokensLabel = 'Start at this many tokens'
export const keepRecentLabel = 'Always keep the newest messages'
export const noteLimitLabel = 'Characters in one note'
export const notesLimitLabel = 'Characters in one person\'s notes'
export const searchResultsLabel = 'Passages in one search'
export const searchCharactersLabel = 'Characters in one search'
export const skillReviewMinutesLabel = 'Minutes of quiet before a skill review'
export const skillReviewTurnsLabel = 'Messages before a skill review'
export const followsDefaultLabel = 'Space default'
export const useDefaultLabel = 'Use the space default'

const strategyLabels: Record<CompactionStrategy, string> = {
    summarization: 'Summarizes older messages',
    sliding_window: 'Drops the oldest messages',
}

export type MemoryField<T> = {
    value: T
    inherited: boolean
    shown: boolean
}

export type MemoryContext = {
    locks?: DefinitionLocks
    contextSize?: number | null
    maxOutputTokens?: number | null
}

export type MemoryProjection = {
    enabled: MemoryField<boolean> & { locked: boolean; notice: string | null }
    compaction: MemoryField<string> & { options: { value: string; label: string }[] }
    compactAt: MemoryField<string> & {
        tokens: boolean
        percent: number | null
        tokenCount: number | null
        options: { value: string; label: string }[]
        hint: string | null
    }
    compactAtTokens: MemoryField<number | null> & { text: string }
    compactAtPercent: MemoryField<number | null> & { text: string }
    keepRecentMessages: MemoryField<number | null> & { text: string; placeholder: string; hint: string }
    maxNoteCharacters: MemoryField<number | null> & { text: string }
    maxNotesCharacters: MemoryField<number | null> & { text: string }
    maxSearchResults: MemoryField<number | null> & { text: string }
    maxSearchCharacters: MemoryField<number | null> & { text: string }
    skillReviewMinutes: MemoryField<number | null> & { text: string }
    skillReviewTurns: MemoryField<number | null> & { text: string }
    startTokens: number | null
}

export type MemoryEdit = {
    enabled?: boolean
    memoryEnabled?: boolean
    compaction?: string
    compactAt?: string | number | null
    compactAtTokens?: number | string | null
    compactAtPercent?: number | string | null
    keepRecentMessages?: number | string | null
    maxNoteCharacters?: number | string | null
    maxNotesCharacters?: number | string | null
    maxSearchResults?: number | string | null
    maxSearchCharacters?: number | string | null
    skillReviewMinutes?: number | string | null
    skillReviewTurns?: number | string | null
    useDefaultStart?: boolean
    useDefaultKeepRecent?: boolean
    useDefaultNoteLimits?: boolean
}

export function projectMemory(bot: BotDefinition, context: MemoryContext = {}): MemoryProjection {
    const memory = bot.memorySettings
    const locked = context.locks != null && !context.locks.memoryChangeable
    const tokens = memory.compactAtTokens != null
    const percent = tokens ? null : memory.compactAtPercent
    const start = tokens ? tokensChoice : percent != null ? String(percent) : String(defaultCompactPercent)
    const startTokens = compactionTokens(
        memory.compactAtTokens,
        memory.compactAtPercent,
        context.contextSize,
        context.maxOutputTokens ?? bot.modelSettings.maxOutputTokens,
    )
    return {
        enabled: {
            value: memory.enabled,
            inherited: context.locks != null && memory.enabled === context.locks.memoryEnabled,
            shown: true,
            locked,
            notice: locked
                ? context.locks?.memoryEnabled
                    ? "This space keeps bots' memory on. An owner or admin can change that under Bot defaults."
                    : "This space keeps bots' memory off. An owner or admin can change that under Bot defaults."
                : null,
        },
        compaction: {
            value: memory.compaction,
            inherited: memory.compaction === 'summarization',
            shown: true,
            options: compactionStrategies.map((strategy) => ({ value: strategy, label: strategyLabels[strategy] })),
        },
        compactAt: {
            value: start,
            inherited: memory.compactAtTokens == null && memory.compactAtPercent == null,
            shown: true,
            tokens,
            percent,
            tokenCount: memory.compactAtTokens,
            options: startChoices(memory),
            hint: startHint(memory, startTokens, context.contextSize, context.maxOutputTokens ?? bot.modelSettings.maxOutputTokens),
        },
        compactAtTokens: {
            value: memory.compactAtTokens,
            text: memory.compactAtTokens == null ? '' : String(memory.compactAtTokens),
            inherited: memory.compactAtTokens == null,
            shown: tokens,
        },
        compactAtPercent: {
            value: memory.compactAtPercent,
            text: memory.compactAtPercent == null ? '' : String(memory.compactAtPercent),
            inherited: memory.compactAtPercent == null,
            shown: !tokens,
        },
        keepRecentMessages: {
            value: memory.keepRecentMessages,
            text: memory.keepRecentMessages == null ? '' : String(memory.keepRecentMessages),
            inherited: memory.keepRecentMessages == null,
            shown: true,
            placeholder: String(defaultKeepRecentMessages),
            hint:
                memory.compaction === 'sliding_window'
                    ? 'These always reach the model. Older ones are dropped.'
                    : 'These stay as written. Older ones are summarized.',
        },
        maxNoteCharacters: {
            value: memory.maxNoteCharacters,
            text: memory.maxNoteCharacters == null ? '' : String(memory.maxNoteCharacters),
            inherited: memory.maxNoteCharacters == null,
            shown: true,
        },
        maxNotesCharacters: {
            value: memory.maxNotesCharacters,
            text: memory.maxNotesCharacters == null ? '' : String(memory.maxNotesCharacters),
            inherited: memory.maxNotesCharacters == null,
            shown: true,
        },
        maxSearchResults: searchLimit(memory.maxSearchResults),
        maxSearchCharacters: searchLimit(memory.maxSearchCharacters),
        skillReviewMinutes: searchLimit(memory.skillReviewMinutes),
        skillReviewTurns: searchLimit(memory.skillReviewTurns),
        startTokens,
    }
}

function searchLimit(value: number | null | undefined): MemoryField<number | null> & { text: string } {
    return { value: value ?? null, text: value == null ? '' : String(value), inherited: value == null, shown: value !== undefined }
}

export function memoryEditsFrom(edit: MemoryEdit): DefinitionEdits {
    const memory: MemorySettingsEdit = {}
    if (typeof edit.memoryEnabled === 'boolean') memory.enabled = edit.memoryEnabled
    if (typeof edit.enabled === 'boolean') memory.enabled = edit.enabled
    if (edit.compaction !== undefined) memory.compaction = canonicalCompaction(edit.compaction)
    if (edit.useDefaultStart) {
        memory.compactAtTokens = null
        memory.compactAtPercent = null
    }
    if ('compactAt' in edit) applyStartChoice(memory, edit.compactAt)
    if ('compactAtTokens' in edit) memory.compactAtTokens = edit.compactAtTokens ?? null
    if ('compactAtPercent' in edit) memory.compactAtPercent = edit.compactAtPercent ?? null
    if (edit.useDefaultKeepRecent) memory.keepRecentMessages = null
    if ('keepRecentMessages' in edit) memory.keepRecentMessages = edit.keepRecentMessages ?? null
    if (edit.useDefaultNoteLimits) {
        memory.maxNoteCharacters = null
        memory.maxNotesCharacters = null
    }
    if ('maxNoteCharacters' in edit) memory.maxNoteCharacters = edit.maxNoteCharacters ?? null
    if ('maxNotesCharacters' in edit) memory.maxNotesCharacters = edit.maxNotesCharacters ?? null
    if ('maxSearchResults' in edit) memory.maxSearchResults = edit.maxSearchResults ?? null
    if ('maxSearchCharacters' in edit) memory.maxSearchCharacters = edit.maxSearchCharacters ?? null
    if ('skillReviewMinutes' in edit) memory.skillReviewMinutes = edit.skillReviewMinutes ?? null
    if ('skillReviewTurns' in edit) memory.skillReviewTurns = edit.skillReviewTurns ?? null
    return Object.keys(memory).length > 0 ? { memorySettings: memory } : {}
}

export function mergeMemoryEdits(saved: DefinitionEdits, extra: DefinitionEdits): DefinitionEdits {
    return {
        ...saved,
        ...extra,
        memorySettings: extra.memorySettings ? { ...saved.memorySettings, ...extra.memorySettings } : saved.memorySettings,
    }
}

export function memorySaveProblem(saved: BotDefinition, edits: DefinitionEdits, locks?: DefinitionLocks): string | null {
    let preview: BotDefinition
    try {
        preview = previewDefinition(saved, edits)
    } catch (error) {
        if (error instanceof DefinitionProblem) return error.message
        throw error
    }
    if (preview.memorySettings.enabled && locks && !locks.memoryEnabled && !locks.memoryChangeable) {
        return "This space keeps bots' memory off. An owner or admin can change that under Bot defaults."
    }
    return null
}

export function startChoices(memory: MemorySettings): { value: string; label: string }[] {
    const shares: number[] = [...compactPercentPresets]
    if (memory.compactAtTokens == null && memory.compactAtPercent != null && !shares.includes(memory.compactAtPercent)) {
        shares.push(memory.compactAtPercent)
        shares.sort((left, right) => left - right)
    }
    return [
        ...shares.map((share) => ({ value: String(share), label: `${share}% of the model's context` })),
        { value: tokensChoice, label: 'A number of tokens' },
    ]
}

function applyStartChoice(memory: MemorySettingsEdit, choice: string | number | null | undefined) {
    if (choice == null || choice === '') {
        memory.compactAtTokens = null
        memory.compactAtPercent = null
        return
    }
    if (choice === tokensChoice) {
        memory.compactAtPercent = null
        return
    }
    memory.compactAtTokens = null
    memory.compactAtPercent = choice
}

function startHint(
    memory: MemorySettings,
    tokens: number | null,
    contextSize: number | null | undefined,
    maxOutputTokens: number | null | undefined,
): string | null {
    if (tokens == null || contextSize == null || contextSize <= 0) return null
    if (memory.compactAtTokens == null) return `About ${tokens.toLocaleString('en-US')} tokens on this model.`
    const usable = Math.max(1, contextSize - (maxOutputTokens != null && maxOutputTokens > 0 ? maxOutputTokens : 4096))
    return tokens >= usable
        ? 'More than this model can read, so only its own limit shortens the conversation.'
        : `About ${Math.max(1, Math.floor((tokens * 100) / usable))}% of what this model can read.`
}
