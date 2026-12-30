import { readCharacter, type Character } from './character.ts'
import { readMemoryService, type MemoryService } from './memoryService.ts'
// Contract v1 bot definition: read BotDetail, edit a draft, and build UpdateBotRequest / CreateBotRequest.
// A null request field keeps the stored value. A nested object replaces that object, so it is sent only when
// this draft changed it, and then it carries the loaded fallbacks, note limits, sandbox size, and judged-check limit.

export const nameLimit = 200
export const descriptionLimit = 2_000
export const instructionsLimit = 32_000
export const modelLimit = 200
export const handleLimit = 100
export const symbolLimit = 16
export const buildLimit = 1_000
export const outputTokenLimit = 1_000_000
export const effortLimit = 32
export const compactTokenLimit = 10_000_000
export const compactPercentLimit = 100
export const keepRecentLimit = 10_000
export const defaultKeepRecentMessages = 6
export const defaultCompactPercent = 50
export const defaultCompactCeilingTokens = 64_000
export const defaultReserveTokens = 4096
export const noLimit = 2_147_483_647
const stemRoom = 8
const compactionChoices = ['summarization', 'sliding_window'] as const

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const handlePattern = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/
const emptyId = '00000000-0000-0000-0000-000000000000'

export class DefinitionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'DefinitionProblem'
    }
}

export class StaleDefinition extends Error {
    readonly fields: string[]

    constructor(fields: string[]) {
        super('This bot changed somewhere else. Reload it before saving.')
        this.name = 'StaleDefinition'
        this.fields = fields
    }
}

export type ModelFallback = { connectionId: string; model: string }

export type ModelSettings = {
    imageReader?: ModelFallback | null
    temperature: number | null
    maxOutputTokens: number | null
    reasoningEffort: string | null
    webSearch: string
    structuredOutput: boolean
    fallbacks: ModelFallback[]
    useSpaceFallbacks: boolean
}

export type MemorySettings = {
    enabled: boolean
    compaction: string
    compactAtTokens: number | null
    compactAtPercent: number | null
    keepRecentMessages: number | null
    maxNoteCharacters: number | null
    maxNotesCharacters: number | null
    /** Left out when the server does not have search by meaning. */
    maxSearchResults?: number | null
    maxSearchCharacters?: number | null
    /** Left out when the server does not say. A save without it keeps what is stored. */
    useMemoryService?: boolean
    /** Left out when the server does not have skill reviews. */
    skillReviewMinutes?: number | null
    skillReviewTurns?: number | null
}

export type ScreenReader = { modelConnectionId: string; model: string }

export type SandboxSettings = {
    network: string
    allowedHosts: string[]
    idleTimeoutMinutes: number | null
    desktop: boolean
    screenReader: ScreenReader | null
    size: string | null
    cpu: number | null
    memoryMb: number | null
}

export type BuildLimits = { maxChildren: number | null; maxDepthBelow: number | null }

export type RunLimits = {
    maxSteps: number | null
    maxTokens: number | null
    maxDelegations: number | null
    maxJudgedChecks: number | null
}

export type SpriteFrame = {
    frame: number
    milliseconds: number
    x: number
    y: number
    turn: number
    zoom: number
}

export type SpriteSheet = { frameWidth: number; frameHeight: number; states: Record<string, SpriteFrame[]> }

export type Avatar = {
    character?: Character | null
    emoji: string | null
    fileId: string | null
    sheetFileId: string | null
    sheet: SpriteSheet | null
    liveFace: boolean
}

export type VoiceChoice = { connectionId: string; model: string; voice: string | null }
export type BotVoice = { speak: VoiceChoice | null; live: VoiceChoice | null }

export type BotDefinition = {
    id: string
    name: string
    handle: string
    handleChosen: boolean
    avatar: Avatar
    descriptionForBots: string
    instructions: string
    modelConnectionId: string
    model: string
    modelSettings: ModelSettings
    memorySettings: MemorySettings
    sandboxPolicy: string
    sandboxSettings: SandboxSettings
    sandboxSharedWith: string[]
    status: string
    parentBotId: string | null
    depth: number
    buildLimits: BuildLimits
    runLimits: RunLimits
    createdByUserId: string | null
    createdByBotId: string | null
    acceptsBotRequests: boolean
    suggestRules: boolean
    initiativeAllowed: boolean
    voice: BotVoice | null
    ignoresSpaceInstructions: boolean
    approvalLevel: string
    simliFaceId: string | null
    talkingAvatarId: string | null
    /** The service this server sends conversations to, for showing only. */
    memoryService?: MemoryService | null
}

export type DefinitionLocks = {
    memoryChangeable: boolean
    memoryEnabled: boolean
    sandboxChangeable: boolean
    sandboxPolicy: string
    sandboxNetwork: string
    sandboxDesktop: boolean
    limitsChangeable: boolean
    maxSteps?: number | null
    maxTokens?: number | null
    maxDelegations?: number | null
    maxJudgedChecks?: number | null
}

export type ModelSettingsEdit = Partial<{
    imageReader: ModelFallback | null
    temperature: number | string | null
    maxOutputTokens: number | string | null
    reasoningEffort: string | null
    webSearch: string
    structuredOutput: boolean
    fallbacks: ModelFallback[] | null
    useSpaceFallbacks: boolean
}>

export type MemorySettingsEdit = Partial<{
    enabled: boolean
    compaction: string
    compactAtTokens: number | string | null
    compactAtPercent: number | string | null
    keepRecentMessages: number | string | null
    maxNoteCharacters: number | string | null
    maxNotesCharacters: number | string | null
    maxSearchResults: number | string | null
    maxSearchCharacters: number | string | null
    useMemoryService: boolean
    skillReviewMinutes: number | string | null
    skillReviewTurns: number | string | null
}>
export type BuildLimitsEdit = Partial<{
    maxChildren: number | string | null
    maxDepthBelow: number | string | null
}>
export type RunLimitsEdit = Partial<{
    maxSteps: number | string | null
    maxTokens: number | string | null
    maxDelegations: number | string | null
    maxJudgedChecks: number | string | null
}>
export type RunLimitCeilings = {
    maxSteps: number | null
    maxTokens: number | null
    maxDelegations: number | null
    maxJudgedChecks?: number | null
}
export type SandboxSettingsEdit = Partial<SandboxSettings>
export type AvatarEdit = Partial<Pick<Avatar, 'character' | 'emoji' | 'fileId' | 'sheetFileId' | 'sheet'>>
export type VoiceEdit = Partial<{ speak: VoiceChoice | null; live: VoiceChoice | null }>

export type DefinitionEdits = {
    name?: string
    handle?: string
    handleFollowsName?: boolean
    descriptionForBots?: string
    instructions?: string
    ignoresSpaceInstructions?: boolean
    modelConnectionId?: string
    model?: string
    modelSettings?: ModelSettingsEdit
    memorySettings?: MemorySettingsEdit
    sandboxPolicy?: string
    sandboxSettings?: SandboxSettingsEdit
    sandboxSharedWith?: string[]
    buildLimits?: BuildLimitsEdit
    runLimits?: RunLimitsEdit
    voice?: VoiceEdit | null
    acceptsBotRequests?: boolean
    suggestRules?: boolean
    initiativeAllowed?: boolean
    approvalLevel?: string
    simliFaceId?: string | null
    talkingAvatarId?: string | null
    avatar?: AvatarEdit
}

export type Draft = {
    saved: BotDefinition
    baseline: string
    edits: DefinitionEdits
    locks?: DefinitionLocks
    runCeilings?: RunLimitCeilings
}

export type UpdateBotRequest = {
    name: string | null
    handle: string | null
    handleFollowsName: boolean | null
    avatar: Avatar | null
    descriptionForBots: string | null
    instructions: string | null
    ignoresSpaceInstructions: boolean | null
    modelConnectionId: string | null
    model: string | null
    modelSettings: ModelSettings | null
    memorySettings: MemorySettings | null
    sandboxPolicy: string | null
    sandboxSettings: SandboxSettings | null
    sandboxSharedWith: string[] | null
    buildLimits: BuildLimits | null
    runLimits: RunLimits | null
    voice: BotVoice | null
    acceptsBotRequests: boolean | null
    suggestRules: boolean | null
    initiativeAllowed: boolean | null
    approvalLevel: string | null
    simliFaceId: string | null
    talkingAvatarId: string | null
}

export type CreateBotRequest = {
    name: string | null
    instructions: string | null
    modelConnectionId: string
    model: string | null
    parentBotId: string | null
    requestId: string | null
}

export type BotSummary = {
    id: string
    name: string
    handle: string
    instructions: string
    modelConnectionId: string
    model: string
    status: string
    parentBotId: string | null
    madeByBotId: string | null
}

export type SavePlan =
    | { ok: true; body: UpdateBotRequest; empty: boolean }
    | { ok: false; fields: string[] }

const compared: (keyof BotDefinition)[] = [
    'name',
    'handle',
    'descriptionForBots',
    'instructions',
    'ignoresSpaceInstructions',
    'modelConnectionId',
    'model',
    'modelSettings',
    'memorySettings',
    'sandboxPolicy',
    'sandboxSettings',
    'sandboxSharedWith',
    'buildLimits',
    'runLimits',
    'voice',
    'acceptsBotRequests',
    'suggestRules',
    'initiativeAllowed',
    'approvalLevel',
    'simliFaceId',
    'talkingAvatarId',
    'avatar',
]

export function requestIdPolicy(status: number): 'reuse' | 'replace' {
    return status === 0 || status >= 500 ? 'reuse' : 'replace'
}

export function slug(name: string): string {
    let value = ''
    let separated = false
    for (const letter of name.trim().toLowerCase()) {
        if ((letter >= 'a' && letter <= 'z') || (letter >= '0' && letter <= '9')) {
            if (separated && value.length > 0) value += '-'
            separated = false
            value += letter
        } else {
            separated = true
        }
    }
    return value
}

export function stem(name: string): string {
    return cutStem(slug(name))
}

export function followsHandle(handle: string, name: string): boolean {
    return handle.length === 0 || made(handle, stem(name)) || made(handle, legacyStem(name))
}

export function fingerprint(bot: BotDefinition): string {
    return canonical(bot)
}

export function draftFrom(saved: BotDefinition, locks?: DefinitionLocks, runCeilings?: RunLimitCeilings): Draft {
    return {
        saved: copy(saved),
        baseline: fingerprint(saved),
        edits: {},
        locks: locks ? copy(locks) : undefined,
        runCeilings: runCeilings ? copy(runCeilings) : undefined,
    }
}

export function previewDefinition(saved: BotDefinition, edits: DefinitionEdits): BotDefinition {
    const next = copy(saved)
    if (edits.name !== undefined) next.name = edits.name.trim()
    if (edits.handle !== undefined) next.handle = edits.handle.trim()
    else if (
        next.name !== saved.name &&
        !saved.handleChosen &&
        followsHandle(saved.handle, saved.name) &&
        slug(next.name).length > 0
    ) {
        next.handle = stem(next.name)
    }
    if (edits.descriptionForBots !== undefined) next.descriptionForBots = edits.descriptionForBots
    if (edits.instructions !== undefined) next.instructions = edits.instructions
    if (edits.ignoresSpaceInstructions !== undefined) next.ignoresSpaceInstructions = edits.ignoresSpaceInstructions
    if (edits.modelConnectionId !== undefined) next.modelConnectionId = edits.modelConnectionId.trim()
    if (edits.model !== undefined) next.model = edits.model.trim()
    if (edits.modelSettings) next.modelSettings = mergeModel(saved.modelSettings, edits.modelSettings)
    if (edits.memorySettings) next.memorySettings = mergeMemory(saved.memorySettings, edits.memorySettings)
    if (edits.sandboxPolicy !== undefined) next.sandboxPolicy = edits.sandboxPolicy
    if (edits.sandboxSettings) next.sandboxSettings = mergeSandbox(saved.sandboxSettings, edits.sandboxSettings)
    if (edits.sandboxSharedWith) next.sandboxSharedWith = unique(edits.sandboxSharedWith)
    if (edits.buildLimits) next.buildLimits = mergeBuild(saved.buildLimits, edits.buildLimits)
    if (edits.runLimits) next.runLimits = mergeRuns(saved.runLimits, edits.runLimits)
    if ('voice' in edits) next.voice = edits.voice === null ? null : mergeVoice(saved.voice, edits.voice ?? {})
    if (edits.acceptsBotRequests !== undefined) next.acceptsBotRequests = edits.acceptsBotRequests
    if (edits.suggestRules !== undefined) next.suggestRules = edits.suggestRules
    if (edits.initiativeAllowed !== undefined) next.initiativeAllowed = edits.initiativeAllowed
    if (edits.approvalLevel !== undefined) next.approvalLevel = edits.approvalLevel
    if (edits.simliFaceId !== undefined && edits.simliFaceId !== null) next.simliFaceId = emptyToNull(edits.simliFaceId.trim())
    if (edits.talkingAvatarId !== undefined && edits.talkingAvatarId !== null) {
        next.talkingAvatarId = emptyToNull(edits.talkingAvatarId.trim())
    }
    if (edits.avatar) next.avatar = mergeAvatar(saved.avatar, edits.avatar)
    return next
}

export function validateDefinition(
    saved: BotDefinition,
    edits: DefinitionEdits,
    locks?: DefinitionLocks,
    ceilings?: RunLimitCeilings,
): string | null {
    if (edits.avatar && 'sheetFileId' in edits.avatar && (edits.avatar.sheetFileId ?? null) !== saved.avatar.sheetFileId) {
        return 'An animated look can no longer be replaced. Save leaves the current one in place.'
    }
    if (saved.handleChosen && edits.handleFollowsName === true) return 'A chosen handle no longer follows the name.'
    let merged: BotDefinition
    try {
        merged = previewDefinition(saved, edits)
    } catch (error) {
        if (error instanceof DefinitionProblem) return error.message
        throw error
    }
    if (changed(saved, merged, 'name') && (!merged.name || merged.name.length > nameLimit)) {
        return `Give the bot a name of up to ${nameLimit} characters.`
    }
    if (changed(saved, merged, 'descriptionForBots') && merged.descriptionForBots.length > descriptionLimit) {
        return `Keep what this bot is for under ${descriptionLimit} characters.`
    }
    if (changed(saved, merged, 'instructions') && merged.instructions.length > instructionsLimit) {
        return `Keep the instructions under ${instructionsLimit} characters.`
    }
    if (changed(saved, merged, 'handle') && (merged.handle.length > handleLimit || !handlePattern.test(merged.handle))) {
        return `A handle is up to ${handleLimit} lower-case letters, digits, and hyphens, and starts and ends with a letter or digit.`
    }
    if (changed(saved, merged, 'model') && (!merged.model || merged.model.length > modelLimit)) return 'Choose a model for the bot.'
    if (changed(saved, merged, 'modelConnectionId') && !uuidPattern.test(merged.modelConnectionId)) {
        return 'Choose a model connection of this space.'
    }
    if (changed(saved, merged, 'modelSettings')) {
        const temperature = merged.modelSettings.temperature
        if (temperature !== null && (!Number.isFinite(temperature) || temperature < 0 || temperature > 2)) {
            return 'Enter a temperature from 0 to 2.'
        }
        const tokens = merged.modelSettings.maxOutputTokens
        if (tokens !== null && (!Number.isInteger(tokens) || tokens < 1 || tokens > outputTokenLimit)) {
            return 'Enter a whole number from 1 to 1,000,000 tokens.'
        }
        if (!['off', 'automatic', 'on'].includes(merged.modelSettings.webSearch)) return 'Choose web search off, automatic, or on.'
        const effort = merged.modelSettings.reasoningEffort
        if (effort && effort.length > effortLimit) return `A reasoning effort is one word of up to ${effortLimit} characters.`
        for (const fallback of merged.modelSettings.fallbacks) {
            if (!uuidPattern.test(fallback.connectionId) || !fallback.model || fallback.model.length > modelLimit) {
                return 'Choose a model connection and model for each fallback.'
            }
        }
    }
    if (edits.sandboxSettings && 'screenReader' in edits.sandboxSettings && merged.sandboxSettings.screenReader) {
        const reader = merged.sandboxSettings.screenReader
        if (!uuidPattern.test(reader.modelConnectionId) || reader.modelConnectionId === emptyId) {
            return 'Choose a model connection of this space to read the screen, or let the bot\'s own model do it.'
        }
        if (!reader.model || reader.model.length > modelLimit) {
            return "Choose a model to read the screen, or let the bot's own model do it."
        }
    }
    if (changed(saved, merged, 'avatar') && (merged.avatar.emoji?.length ?? 0) > symbolLimit) {
        return `Keep the avatar symbol to ${symbolLimit} characters.`
    }
    if (edits.simliFaceId !== undefined && edits.simliFaceId !== null && edits.simliFaceId.trim()) {
        const face = edits.simliFaceId.trim()
        if (face === emptyId || !uuidPattern.test(face)) return 'Paste the face ID from Simli, or leave it empty.'
    }
    if (edits.talkingAvatarId !== undefined && edits.talkingAvatarId !== null && edits.talkingAvatarId.trim()) {
        if (!/^[\w-]{1,100}$/.test(edits.talkingAvatarId.trim())) {
            return 'Enter a Talking Avatar ID, such as ava4, or leave it empty.'
        }
    }
    if (changed(saved, merged, 'approvalLevel') && !['space', 'writes', 'risky', 'never'].includes(merged.approvalLevel)) {
        return 'Choose an approval level of space, writes, risky, or never.'
    }
    if (changed(saved, merged, 'memorySettings')) {
        const memoryProblem = memoryProblemOf(merged.memorySettings)
        if (memoryProblem) return memoryProblem
    }
    if (changed(saved, merged, 'buildLimits')) {
        for (const value of [merged.buildLimits.maxChildren, merged.buildLimits.maxDepthBelow]) {
            if (value !== null && (!Number.isInteger(value) || value < 0 || value > buildLimit)) {
                return `A build limit is a whole number from 0 to ${buildLimit}.`
            }
        }
    }
    if (changed(saved, merged, 'runLimits')) {
        const runProblem = runLimitProblemOf(merged.runLimits, ceilings)
        if (runProblem) return runProblem
    }
    return lockProblem(merged, locks)
}

export function lockProblem(bot: BotDefinition, locks?: DefinitionLocks): string | null {
    if (!locks) return null
    if (bot.memorySettings.enabled && !locks.memoryEnabled && !locks.memoryChangeable) {
        return "This space keeps bots' memory off. An owner or admin can change that under Bot defaults."
    }
    if (!locks.sandboxChangeable) {
        if (reachPolicy(bot.sandboxPolicy) > reachPolicy(locks.sandboxPolicy)) {
            return locks.sandboxPolicy === 'none'
                ? 'This space keeps bots without a sandbox. An owner or admin can change that under Bot defaults.'
                : "This space keeps bots' sandboxes shared no more widely than its default. An owner or admin can change that under Bot defaults."
        }
        if (bot.sandboxPolicy !== 'none' && reachNetwork(bot.sandboxSettings.network) > reachNetwork(locks.sandboxNetwork)) {
            return "This space keeps bots' sandboxes to the network its default allows. An owner or admin can change that under Bot defaults."
        }
        if (bot.sandboxPolicy !== 'none' && bot.sandboxSettings.desktop && !locks.sandboxDesktop) {
            return "This space keeps bots' sandboxes without a screen. An owner or admin can change that under Bot defaults."
        }
    }
    if (!locks.limitsChangeable) {
        const ceilings: [number | null | undefined, number | null, string][] = [
            [locks.maxSteps, bot.runLimits.maxSteps, 'model calls'],
            [locks.maxTokens, bot.runLimits.maxTokens, 'tokens'],
            [locks.maxDelegations, bot.runLimits.maxDelegations, 'handoffs'],
            [locks.maxJudgedChecks, bot.runLimits.maxJudgedChecks, 'rule checks'],
        ]
        for (const [ceiling, value, name] of ceilings) {
            if (ceiling != null && value != null && value > ceiling) {
                return `The limit on ${name} cannot be higher than the space default while that default is locked.`
            }
        }
    }
    return null
}

export function updateRequest(saved: BotDefinition, edits: DefinitionEdits): UpdateBotRequest {
    const merged = previewDefinition(saved, edits)
    const send = <K extends keyof BotDefinition>(key: K) => changed(saved, merged, key)
    return {
        name: send('name') ? merged.name : null,
        handle: send('handle') ? merged.handle : null,
        handleFollowsName: handleFollows(saved, merged, edits),
        avatar: send('avatar') ? { ...merged.avatar, sheetFileId: saved.avatar.sheetFileId, sheet: saved.avatar.sheet } : null,
        descriptionForBots: send('descriptionForBots') ? merged.descriptionForBots : null,
        instructions: send('instructions') ? merged.instructions : null,
        ignoresSpaceInstructions: send('ignoresSpaceInstructions') ? merged.ignoresSpaceInstructions : null,
        modelConnectionId: send('modelConnectionId') ? merged.modelConnectionId : null,
        model: send('model') ? merged.model : null,
        modelSettings: send('modelSettings') ? copy(merged.modelSettings) : null,
        memorySettings: send('memorySettings') ? copy(merged.memorySettings) : null,
        sandboxPolicy: send('sandboxPolicy') ? merged.sandboxPolicy : null,
        sandboxSettings: send('sandboxSettings') ? copy(merged.sandboxSettings) : null,
        sandboxSharedWith: send('sandboxSharedWith') ? merged.sandboxSharedWith : null,
        buildLimits: send('buildLimits') ? { ...merged.buildLimits } : null,
        runLimits: send('runLimits') ? { ...merged.runLimits } : null,
        voice: voiceWire(saved, edits, merged),
        acceptsBotRequests: send('acceptsBotRequests') ? merged.acceptsBotRequests : null,
        suggestRules: send('suggestRules') ? merged.suggestRules : null,
        initiativeAllowed: send('initiativeAllowed') ? merged.initiativeAllowed : null,
        approvalLevel: send('approvalLevel') ? merged.approvalLevel : null,
        simliFaceId: textWire(saved.simliFaceId, edits.simliFaceId),
        talkingAvatarId: textWire(saved.talkingAvatarId, edits.talkingAvatarId),
    }
}

export function planSave(saved: BotDefinition, current: BotDefinition, edits: DefinitionEdits): SavePlan {
    const merged = previewDefinition(saved, edits)
    if (same(merged, current)) return { ok: true, body: blankUpdate(), empty: true }
    const fields: string[] = []
    // The two provider IDs form one exclusive choice, even across concurrent edits.
    const faceChanged = changed(saved, merged, 'simliFaceId') || changed(saved, merged, 'talkingAvatarId')
    for (const key of compared) {
        const face = key === 'simliFaceId' || key === 'talkingAvatarId'
        if (!(face && faceChanged) && !changed(saved, merged, key)) continue
        if (!same(saved[key], current[key]) && !same(current[key], merged[key])) fields.push(key)
    }
    if (fields.length > 0) return { ok: false, fields }
    const body = updateRequest(saved, edits)
    return { ok: true, body, empty: blank(body) }
}

export function createBotRequest(input: {
    name?: string | null
    instructions?: string | null
    modelConnectionId: string
    model?: string | null
    parentBotId?: string | null
    requestId?: string | null
}): CreateBotRequest {
    const name = input.name?.trim() ?? ''
    if (!name || name.length > nameLimit) throw new DefinitionProblem(`Give the bot a name of up to ${nameLimit} characters.`)
    const instructions = input.instructions ?? ''
    if (instructions.length > instructionsLimit) {
        throw new DefinitionProblem(`Keep the instructions under ${instructionsLimit} characters.`)
    }
    const model = input.model?.trim() ?? ''
    if (!model || model.length > modelLimit) throw new DefinitionProblem('Choose a model for the bot.')
    if (!uuidPattern.test(input.modelConnectionId) || input.modelConnectionId === emptyId) {
        throw new DefinitionProblem('Choose a model connection of this space.')
    }
    const requestId = input.requestId ?? null
    if (requestId !== null && (requestId === emptyId || !uuidPattern.test(requestId))) {
        throw new DefinitionProblem('Choose a request id that is not empty.')
    }
    const parent = input.parentBotId ?? null
    if (parent !== null && !uuidPattern.test(parent)) throw new DefinitionProblem('Choose a parent bot of this space.')
    return {
        name,
        instructions,
        modelConnectionId: input.modelConnectionId,
        model,
        parentBotId: parent,
        requestId,
    }
}

export function readBotDetail(value: unknown): BotDefinition {
    const record = objectOf(value, 'bot')
    const avatar = readAvatar(record.avatar)
    const modelSettings = readModel(record.modelSettings)
    const memory = readMemory(record.memorySettings)
    const sandbox = readSandbox(record.sandboxSettings)
    return {
        id: text(record, 'id'),
        name: text(record, 'name'),
        handle: text(record, 'handle'),
        handleChosen: bool(record, 'handleChosen', false),
        avatar,
        descriptionForBots: text(record, 'descriptionForBots'),
        instructions: text(record, 'instructions'),
        modelConnectionId: text(record, 'modelConnectionId'),
        model: text(record, 'model'),
        modelSettings,
        memorySettings: memory,
        sandboxPolicy: text(record, 'sandboxPolicy'),
        sandboxSettings: sandbox,
        sandboxSharedWith: unique(strings(record, 'sandboxSharedWith')),
        status: text(record, 'status'),
        parentBotId: optionalText(record, 'parentBotId'),
        depth: requiredWhole(record, 'depth'),
        buildLimits: {
            maxChildren: optionalWhole(objectOf(record.buildLimits, 'buildLimits'), 'maxChildren'),
            maxDepthBelow: optionalWhole(objectOf(record.buildLimits, 'buildLimits'), 'maxDepthBelow'),
        },
        runLimits: readRuns(record.runLimits),
        createdByUserId: optionalText(record, 'createdByUserId'),
        createdByBotId: optionalText(record, 'createdByBotId'),
        acceptsBotRequests: bool(record, 'acceptsBotRequests', true),
        suggestRules: bool(record, 'suggestRules', true),
        initiativeAllowed: bool(record, 'initiativeAllowed', true),
        voice: record.voice == null ? null : readVoice(record.voice),
        ignoresSpaceInstructions: bool(record, 'ignoresSpaceInstructions', false),
        approvalLevel: typeof record.approvalLevel === 'string' ? record.approvalLevel : 'space',
        simliFaceId: optionalText(record, 'simliFaceId'),
        talkingAvatarId: optionalText(record, 'talkingAvatarId'),
        ...('memoryService' in record && { memoryService: readMemoryService(record.memoryService) }),
    }
}

export function readBotSummary(value: unknown): BotSummary {
    const record = objectOf(value, 'bot')
    return {
        id: text(record, 'id'),
        name: text(record, 'name'),
        handle: text(record, 'handle'),
        instructions: text(record, 'instructions'),
        modelConnectionId: text(record, 'modelConnectionId'),
        model: text(record, 'model'),
        status: text(record, 'status'),
        parentBotId: optionalText(record, 'parentBotId'),
        madeByBotId: optionalText(record, 'madeByBotId'),
    }
}

export function readLocks(value: unknown): DefinitionLocks | undefined {
    if (!value || typeof value !== 'object') return undefined
    const record = value as Record<string, unknown>
    if (
        typeof record.memoryChangeable !== 'boolean' ||
        typeof record.memoryEnabled !== 'boolean' ||
        typeof record.sandboxChangeable !== 'boolean'
    ) {
        return undefined
    }
    return {
        memoryChangeable: record.memoryChangeable,
        memoryEnabled: record.memoryEnabled,
        sandboxChangeable: record.sandboxChangeable,
        sandboxPolicy: typeof record.sandboxPolicy === 'string' ? record.sandboxPolicy : 'none',
        sandboxNetwork: typeof record.sandboxNetwork === 'string' ? record.sandboxNetwork : 'off',
        sandboxDesktop: record.sandboxDesktop === true,
        limitsChangeable: record.limitsChangeable !== false,
        maxSteps: optionalWhole(record, 'maxSteps'),
        maxTokens: optionalWhole(record, 'maxTokens'),
        maxDelegations: optionalWhole(record, 'maxDelegations'),
        maxJudgedChecks: optionalWhole(record, 'maxJudgedChecks'),
    }
}

/** Crew's definition action, plus the loaded document an update sends back as `saved`. */
export function toCrewDefinition(draft: Draft) {
    const bot = previewDefinition(draft.saved, draft.edits)
    return {
        ...bot,
        followsName: !bot.handleChosen && followsHandle(bot.handle, bot.name),
        character: bot.avatar.character ?? undefined,
        emoji: bot.avatar.emoji ?? undefined,
        fileId: bot.avatar.fileId ?? undefined,
        sheetFileId: bot.avatar.sheetFileId ?? undefined,
        liveFace: bot.avatar.liveFace,
        memoryEnabled: bot.memorySettings.enabled,
        compaction: bot.memorySettings.compaction,
        compactAtTokens: bot.memorySettings.compactAtTokens,
        compactAtPercent: bot.memorySettings.compactAtPercent,
        keepRecentMessages: bot.memorySettings.keepRecentMessages,
        maxNoteCharacters: bot.memorySettings.maxNoteCharacters,
        maxNotesCharacters: bot.memorySettings.maxNotesCharacters,
        maxChildren: bot.buildLimits.maxChildren,
        maxDepthBelow: bot.buildLimits.maxDepthBelow,
        maxSteps: bot.runLimits.maxSteps,
        maxTokens: bot.runLimits.maxTokens,
        maxDelegations: bot.runLimits.maxDelegations,
        maxJudgedChecks: bot.runLimits.maxJudgedChecks,
        temperature: bot.modelSettings.temperature,
        maxOutputTokens: bot.modelSettings.maxOutputTokens,
        reasoningEffort: bot.modelSettings.reasoningEffort,
        webSearch: bot.modelSettings.webSearch,
        structuredOutput: bot.modelSettings.structuredOutput,
        screenReader: bot.sandboxSettings.screenReader,
        saved: draft.saved,
        baseline: draft.baseline,
        edits: draft.edits,
        locks: draft.locks,
        runCeilings: draft.runCeilings,
    }
}

export function editsFromAction(args: Record<string, unknown>): DefinitionEdits {
    const edits: DefinitionEdits = {}
    if (typeof args.name === 'string') edits.name = args.name
    if (typeof args.descriptionForBots === 'string') edits.descriptionForBots = args.descriptionForBots
    else if (typeof args.description === 'string') edits.descriptionForBots = args.description
    if (typeof args.instructions === 'string') edits.instructions = args.instructions
    if (typeof args.handle === 'string') edits.handle = args.handle
    if (typeof args.handleFollowsName === 'boolean') edits.handleFollowsName = args.handleFollowsName
    if (typeof args.approvalLevel === 'string') edits.approvalLevel = args.approvalLevel
    else if (typeof args.approval === 'string') edits.approvalLevel = args.approval
    if (typeof args.modelConnectionId === 'string') edits.modelConnectionId = args.modelConnectionId
    else if (typeof args.connection === 'string') edits.modelConnectionId = args.connection
    if (typeof args.model === 'string') edits.model = args.model
    if (typeof args.temperature === 'number' || typeof args.temperature === 'string' || args.temperature === null) {
        edits.modelSettings = { ...edits.modelSettings, temperature: args.temperature }
    }
    if (typeof args.maxOutputTokens === 'number' || typeof args.maxOutputTokens === 'string' || args.maxOutputTokens === null) {
        edits.modelSettings = { ...edits.modelSettings, maxOutputTokens: args.maxOutputTokens }
    }
    if (typeof args.ignoresSpaceInstructions === 'boolean') edits.ignoresSpaceInstructions = args.ignoresSpaceInstructions
    if (typeof args.acceptsBotRequests === 'boolean') edits.acceptsBotRequests = args.acceptsBotRequests
    if (typeof args.suggestRules === 'boolean') edits.suggestRules = args.suggestRules
    if (typeof args.initiativeAllowed === 'boolean') edits.initiativeAllowed = args.initiativeAllowed
    if (typeof args.sandboxPolicy === 'string') edits.sandboxPolicy = args.sandboxPolicy
    if (Array.isArray(args.sandboxSharedWith)) edits.sandboxSharedWith = args.sandboxSharedWith.filter((item) => typeof item === 'string')
    const model = modelEdit(args)
    if (model) edits.modelSettings = { ...edits.modelSettings, ...model }
    const memory = memoryEdit(args)
    if (memory) edits.memorySettings = { ...edits.memorySettings, ...memory }
    if (isRecord(args.sandboxSettings)) edits.sandboxSettings = args.sandboxSettings as SandboxSettingsEdit
    if ('screenReader' in args) {
        edits.sandboxSettings = {
            ...edits.sandboxSettings,
            screenReader: args.screenReader == null ? null : (args.screenReader as SandboxSettings['screenReader']),
        }
    }
    const builds = buildEdit(args)
    if (builds) edits.buildLimits = { ...edits.buildLimits, ...builds }
    const runs = runEdit(args)
    if (runs) edits.runLimits = { ...edits.runLimits, ...runs }
    if ('voice' in args) edits.voice = args.voice === null ? null : (args.voice as VoiceEdit)
    if (typeof args.simliFaceId === 'string') edits.simliFaceId = args.simliFaceId
    if (typeof args.talkingAvatarId === 'string') edits.talkingAvatarId = args.talkingAvatarId
    const avatar: AvatarEdit = {}
    if (typeof args.symbol === 'string') avatar.emoji = args.symbol
    if ('portrait' in args) avatar.fileId = typeof args.portrait === 'string' ? args.portrait : null
    if (isRecord(args.avatar)) Object.assign(avatar, args.avatar)
    if (Object.keys(avatar).length > 0) edits.avatar = avatar
    if (isRecord(args.edits)) Object.assign(edits, args.edits)
    return edits
}

function modelEdit(args: Record<string, unknown>): ModelSettingsEdit | undefined {
    const model: ModelSettingsEdit = {}
    if (isRecord(args.limits)) {
        if ('temperature' in args.limits) model.temperature = args.limits.temperature as number | string | null
        if ('maxOutputTokens' in args.limits) model.maxOutputTokens = args.limits.maxOutputTokens as number | string | null
    }
    if ('reasoningEffort' in args) model.reasoningEffort = args.reasoningEffort == null ? null : String(args.reasoningEffort)
    if ('webSearch' in args) model.webSearch = args.webSearch == null || args.webSearch === '' ? 'off' : String(args.webSearch)
    if (typeof args.structuredOutput === 'boolean') model.structuredOutput = args.structuredOutput
    if ('imageReader' in args) model.imageReader = args.imageReader == null ? null : readImageReader(args.imageReader)
    if (isRecord(args.modelSettings)) Object.assign(model, args.modelSettings)
    return Object.keys(model).length > 0 ? model : undefined
}

function mergeModel(saved: ModelSettings, edit: ModelSettingsEdit): ModelSettings {
    return {
        ...('imageReader' in edit ? { imageReader: edit.imageReader } : saved.imageReader && { imageReader: saved.imageReader }),
        temperature: 'temperature' in edit ? editedDecimal(edit.temperature) : saved.temperature,
        maxOutputTokens: 'maxOutputTokens' in edit ? editedWhole(edit.maxOutputTokens) : saved.maxOutputTokens,
        reasoningEffort: 'reasoningEffort' in edit ? emptyToNull(edit.reasoningEffort?.trim() ?? '') : saved.reasoningEffort,
        webSearch: 'webSearch' in edit ? (edit.webSearch == null || edit.webSearch === '' ? 'off' : edit.webSearch) : saved.webSearch,
        structuredOutput: 'structuredOutput' in edit ? edit.structuredOutput === true : saved.structuredOutput,
        fallbacks:
            'fallbacks' in edit
                ? (edit.fallbacks ?? []).map((item) => ({ connectionId: item.connectionId, model: item.model.trim() }))
                : saved.fallbacks.map((item) => ({ ...item })),
        useSpaceFallbacks:
            'useSpaceFallbacks' in edit && edit.useSpaceFallbacks !== undefined
                ? edit.useSpaceFallbacks === true
                : saved.useSpaceFallbacks,
    }
}

function memoryEdit(args: Record<string, unknown>): MemorySettingsEdit | undefined {
    const memory: MemorySettingsEdit = {}
    if (typeof args.memoryEnabled === 'boolean') memory.enabled = args.memoryEnabled
    if (typeof args.compaction === 'string') memory.compaction = args.compaction
    if ('compactAtTokens' in args) memory.compactAtTokens = wholeEdit(args.compactAtTokens)
    if ('compactAtPercent' in args) memory.compactAtPercent = wholeEdit(args.compactAtPercent)
    if ('keepRecentMessages' in args) memory.keepRecentMessages = wholeEdit(args.keepRecentMessages)
    if ('maxNoteCharacters' in args) memory.maxNoteCharacters = wholeEdit(args.maxNoteCharacters)
    if ('maxNotesCharacters' in args) memory.maxNotesCharacters = wholeEdit(args.maxNotesCharacters)
    if ('maxSearchResults' in args) memory.maxSearchResults = wholeEdit(args.maxSearchResults)
    if ('maxSearchCharacters' in args) memory.maxSearchCharacters = wholeEdit(args.maxSearchCharacters)
    if ('skillReviewMinutes' in args) memory.skillReviewMinutes = wholeEdit(args.skillReviewMinutes)
    if ('skillReviewTurns' in args) memory.skillReviewTurns = wholeEdit(args.skillReviewTurns)
    if (typeof args.useMemoryService === 'boolean') memory.useMemoryService = args.useMemoryService
    if (isRecord(args.memorySettings)) Object.assign(memory, args.memorySettings)
    return Object.keys(memory).length > 0 ? memory : undefined
}

function buildEdit(args: Record<string, unknown>): BuildLimitsEdit | undefined {
    const builds: BuildLimitsEdit = {}
    if ('maxChildren' in args) builds.maxChildren = wholeEdit(args.maxChildren)
    if ('maxDepthBelow' in args) builds.maxDepthBelow = wholeEdit(args.maxDepthBelow)
    if (isRecord(args.buildLimits)) Object.assign(builds, args.buildLimits)
    return Object.keys(builds).length > 0 ? builds : undefined
}

function runEdit(args: Record<string, unknown>): RunLimitsEdit | undefined {
    const runs: RunLimitsEdit = {}
    if ('maxSteps' in args) runs.maxSteps = wholeEdit(args.maxSteps)
    if ('maxTokens' in args) runs.maxTokens = wholeEdit(args.maxTokens)
    if ('maxDelegations' in args) runs.maxDelegations = wholeEdit(args.maxDelegations)
    if ('maxJudgedChecks' in args) runs.maxJudgedChecks = wholeEdit(args.maxJudgedChecks)
    if (isRecord(args.runLimits)) Object.assign(runs, args.runLimits)
    return Object.keys(runs).length > 0 ? runs : undefined
}

function wholeEdit(value: unknown): number | string | null {
    if (value == null || value === '') return null
    if (typeof value === 'number' || typeof value === 'string') return value
    throw new DefinitionProblem('Enter a whole number, or leave the field empty.')
}

export function canonicalCompaction(word: string): string {
    if (word === 'sliding_window' || word === 'truncation') return 'sliding_window'
    if (word === 'summarization' || word === 'none' || word === 'tool_results') return 'summarization'
    throw new DefinitionProblem('Choose how long threads are kept short: summarization or sliding_window.')
}

export function compactionTokens(
    atTokens: number | null,
    atPercent: number | null,
    contextTokens: number | null | undefined,
    maxOutputTokens: number | null | undefined,
): number | null {
    if (atTokens != null && atTokens > 0) return atTokens
    if (contextTokens == null || contextTokens <= 0) return null
    const usable = contextTokens - (maxOutputTokens != null && maxOutputTokens > 0 ? maxOutputTokens : defaultReserveTokens)
    if (usable <= 0) return null
    if (atPercent != null && atPercent > 0 && atPercent <= compactPercentLimit) {
        return Math.max(1, Math.floor((usable * atPercent) / 100))
    }
    return Math.max(1, Math.min(defaultCompactCeilingTokens, Math.floor((usable * defaultCompactPercent) / 100)))
}

function mergeMemory(saved: MemorySettings, edit: MemorySettingsEdit): MemorySettings {
    const tokensEdited = 'compactAtTokens' in edit
    const percentEdited = 'compactAtPercent' in edit
    const compactAtTokens = tokensEdited
        ? editedOptionalWhole(edit.compactAtTokens, 'The size at which a thread is shortened is a whole number of tokens.')
        : saved.compactAtTokens
    const compactAtPercent = percentEdited
        ? editedOptionalWhole(
              edit.compactAtPercent,
              'The share of the model\'s context at which a thread is shortened is a whole number of percent.',
          )
        : saved.compactAtPercent
    const next = {
        enabled: edit.enabled ?? saved.enabled,
        compaction: 'compaction' in edit && edit.compaction !== undefined ? canonicalCompaction(edit.compaction) : saved.compaction,
        compactAtTokens,
        compactAtPercent,
        keepRecentMessages:
            'keepRecentMessages' in edit
                ? editedOptionalWhole(edit.keepRecentMessages, 'The number of recent messages to keep is a whole number.')
                : saved.keepRecentMessages,
        maxNoteCharacters:
            'maxNoteCharacters' in edit
                ? editedOptionalWhole(edit.maxNoteCharacters, 'A note limit is a whole number of characters.')
                : saved.maxNoteCharacters,
        maxNotesCharacters:
            'maxNotesCharacters' in edit
                ? editedOptionalWhole(edit.maxNotesCharacters, 'A note limit is a whole number of characters.')
                : saved.maxNotesCharacters,
        ...mergeSearchLimits(saved, edit),
        ...mergeMemoryService(saved, edit),
        ...mergeSkillReview(saved, edit),
    }
    if (tokensEdited && compactAtTokens != null && !percentEdited) next.compactAtPercent = null
    if (percentEdited && compactAtPercent != null && !tokensEdited) next.compactAtTokens = null
    if (tokensEdited && percentEdited && compactAtTokens != null) next.compactAtPercent = null
    return next
}

function mergeSearchLimits(saved: MemorySettings, edit: MemorySettingsEdit): Partial<MemorySettings> {
    const next: Partial<MemorySettings> = {}
    for (const field of ['maxSearchResults', 'maxSearchCharacters'] as const) {
        if (field in edit) {
            next[field] = editedOptionalWhole(edit[field], 'A search limit is a whole number of 1 or more.')
        } else if (field in saved) next[field] = saved[field]
    }
    return next
}

const skillReview = {
    skillReviewMinutes: { most: 1440, problem: 'Choose from 1 minute to 1,440 minutes of quiet before a skill review.' },
    skillReviewTurns: { most: 200, problem: 'Choose from 1 to 200 messages before a skill review.' },
}
const skillReviewFields = Object.keys(skillReview) as (keyof typeof skillReview)[]

function mergeSkillReview(saved: MemorySettings, edit: MemorySettingsEdit): Partial<MemorySettings> {
    const next: Partial<MemorySettings> = {}
    for (const field of skillReviewFields) {
        if (field in edit) next[field] = editedOptionalWhole(edit[field], skillReview[field].problem)
        else if (field in saved) next[field] = saved[field]
    }
    return next
}

function mergeBuild(saved: BuildLimits, edit: BuildLimitsEdit): BuildLimits {
    return {
        maxChildren:
            'maxChildren' in edit
                ? editedOptionalWhole(edit.maxChildren, `A build limit is a whole number from 0 to ${buildLimit}.`)
                : saved.maxChildren,
        maxDepthBelow:
            'maxDepthBelow' in edit
                ? editedOptionalWhole(edit.maxDepthBelow, `A build limit is a whole number from 0 to ${buildLimit}.`)
                : saved.maxDepthBelow,
    }
}

function mergeRuns(saved: RunLimits, edit: RunLimitsEdit): RunLimits {
    return {
        maxSteps:
            'maxSteps' in edit
                ? editedOptionalWhole(edit.maxSteps, 'The limit on model calls is a whole number of 1 or more.')
                : saved.maxSteps,
        maxTokens:
            'maxTokens' in edit
                ? editedOptionalWhole(edit.maxTokens, 'The limit on tokens is a whole number of 1 or more.')
                : saved.maxTokens,
        maxDelegations:
            'maxDelegations' in edit
                ? editedOptionalWhole(edit.maxDelegations, 'The limit on handoffs is a whole number of 0 or more.')
                : saved.maxDelegations,
        maxJudgedChecks:
            'maxJudgedChecks' in edit
                ? editedOptionalWhole(edit.maxJudgedChecks, 'The limit on rule checks is a whole number of 0 or more.')
                : saved.maxJudgedChecks,
    }
}

function mergeMemoryService(saved: MemorySettings, edit: MemorySettingsEdit): Partial<MemorySettings> {
    const useMemoryService = edit.useMemoryService ?? saved.useMemoryService
    return useMemoryService === undefined ? {} : { useMemoryService }
}

function memoryProblemOf(memory: MemorySettings): string | null {
    if (!compactionChoices.includes(memory.compaction as (typeof compactionChoices)[number])) {
        return 'Choose how long threads are kept short: summarization or sliding_window.'
    }
    if (memory.compactAtTokens !== null && (memory.compactAtTokens <= 0 || memory.compactAtTokens > compactTokenLimit)) {
        return `The size at which a thread is shortened is above zero and at most ${compactTokenLimit} tokens.`
    }
    if (memory.compactAtPercent !== null && (memory.compactAtPercent <= 0 || memory.compactAtPercent > compactPercentLimit)) {
        return `The share of the model's context at which a thread is shortened is from 1 to ${compactPercentLimit} percent.`
    }
    if (memory.keepRecentMessages !== null && (memory.keepRecentMessages < 0 || memory.keepRecentMessages > keepRecentLimit)) {
        return `The number of recent messages to keep is at most ${keepRecentLimit} and cannot be negative.`
    }
    if (memory.maxNoteCharacters !== null && memory.maxNoteCharacters <= 0) {
        return 'A note may hold more than none.'
    }
    if (memory.maxNotesCharacters !== null && memory.maxNotesCharacters <= 0) {
        return "A bot's notes about one person may hold more than none."
    }
    if ([memory.maxSearchResults, memory.maxSearchCharacters].some((limit) => limit != null && limit <= 0)) {
        return 'A search limit is a whole number of 1 or more.'
    }
    for (const field of skillReviewFields) {
        const value = memory[field]
        if (value != null && (value < 1 || value > skillReview[field].most)) return skillReview[field].problem
    }
    return null
}

function runLimitProblemOf(limits: RunLimits, ceilings?: RunLimitCeilings): string | null {
    const steps = limits.maxSteps
    if (steps !== null && (!Number.isInteger(steps) || steps < 1 || aboveCeiling(steps, ceilings?.maxSteps))) {
        return ceilingMessage('model calls', 1, ceilings?.maxSteps)
    }
    const tokens = limits.maxTokens
    if (tokens !== null && (!Number.isInteger(tokens) || tokens < 1 || aboveCeiling(tokens, ceilings?.maxTokens))) {
        return ceilingMessage('tokens', 1, ceilings?.maxTokens)
    }
    const delegations = limits.maxDelegations
    if (delegations !== null && (!Number.isInteger(delegations) || delegations < 0 || aboveCeiling(delegations, ceilings?.maxDelegations))) {
        return ceilingMessage('handoffs', 0, ceilings?.maxDelegations)
    }
    const checks = limits.maxJudgedChecks
    if (checks !== null && (!Number.isInteger(checks) || checks < 0 || aboveCeiling(checks, ceilings?.maxJudgedChecks))) {
        return ceilingMessage('rule checks', 0, ceilings?.maxJudgedChecks)
    }
    return null
}

function aboveCeiling(value: number, ceiling: number | null | undefined): boolean {
    return ceiling != null && ceiling !== noLimit && value > ceiling
}

function ceilingMessage(name: string, least: number, ceiling: number | null | undefined): string {
    if (ceiling == null || ceiling === noLimit) {
        return least === 0
            ? `The limit on ${name} is a whole number of 0 or more.`
            : `The limit on ${name} is a whole number of 1 or more.`
    }
    return `The limit on ${name} is a whole number from ${least} to ${ceiling.toLocaleString('en-US')}, the most this space allows.`
}

function editedOptionalWhole(value: unknown, problem: string): number | null {
    if (value == null || value === '') return null
    const number = optionalNumber(value)
    if (number == null || !Number.isInteger(number)) throw new DefinitionProblem(problem)
    return number
}

function readScreenReader(value: SandboxSettings['screenReader'] | undefined): ScreenReader | null {
    if (value == null) return null
    return { modelConnectionId: value.modelConnectionId, model: value.model.trim() }
}

function mergeSandbox(saved: SandboxSettings, edit: SandboxSettingsEdit): SandboxSettings {
    return {
        network: edit.network ?? saved.network,
        allowedHosts: edit.allowedHosts ? edit.allowedHosts.map((host) => host.trim().toLowerCase()) : [...saved.allowedHosts],
        idleTimeoutMinutes: 'idleTimeoutMinutes' in edit ? edit.idleTimeoutMinutes ?? null : saved.idleTimeoutMinutes,
        desktop: edit.desktop ?? saved.desktop,
        screenReader: 'screenReader' in edit ? readScreenReader(edit.screenReader) : saved.screenReader,
        size: 'size' in edit ? emptyToNull(edit.size?.trim() ?? '') : saved.size,
        cpu: 'cpu' in edit ? edit.cpu ?? null : saved.cpu,
        memoryMb: 'memoryMb' in edit ? edit.memoryMb ?? null : saved.memoryMb,
    }
}

function mergeAvatar(saved: Avatar, edit: AvatarEdit): Avatar {
    return {
        ...saved,
        ...('character' in edit && { character: edit.character }),
        emoji: 'emoji' in edit ? (edit.emoji == null || edit.emoji.trim() === '' ? null : edit.emoji) : saved.emoji,
        fileId: 'fileId' in edit ? edit.fileId ?? null : saved.fileId,
    }
}

function mergeVoice(saved: BotVoice | null, edit: VoiceEdit): BotVoice | null {
    const base = saved ?? { speak: null, live: null }
    const voice = {
        speak: 'speak' in edit ? edit.speak ?? null : base.speak,
        live: 'live' in edit ? edit.live ?? null : base.live,
    }
    return voice.speak === null && voice.live === null ? null : voice
}

function handleFollows(saved: BotDefinition, merged: BotDefinition, edits: DefinitionEdits): boolean | null {
    if (edits.handleFollowsName === true) return saved.handleChosen ? null : true
    if (edits.handleFollowsName === false) return false
    const nameChanged = merged.name !== saved.name
    const handleChanged = merged.handle !== saved.handle
    if (!nameChanged && !handleChanged) return null
    if (saved.handleChosen) return handleChanged ? false : null
    if (edits.handle !== undefined) return false
    if (nameChanged && handleChanged && merged.handle === stem(merged.name) && followsHandle(saved.handle, saved.name)) return true
    return handleChanged ? false : null
}

function voiceWire(saved: BotDefinition, edits: DefinitionEdits, merged: BotDefinition): BotVoice | null {
    if (!('voice' in edits) || same(saved.voice, merged.voice)) return null
    return merged.voice ?? { speak: null, live: null }
}

function textWire(saved: string | null, edit: string | null | undefined): string | null {
    if (edit === undefined || edit === null) return null
    const trimmed = edit.trim()
    if (trimmed === (saved ?? '')) return null
    return trimmed
}

function blankUpdate(): UpdateBotRequest {
    return {
        name: null,
        handle: null,
        handleFollowsName: null,
        avatar: null,
        descriptionForBots: null,
        instructions: null,
        ignoresSpaceInstructions: null,
        modelConnectionId: null,
        model: null,
        modelSettings: null,
        memorySettings: null,
        sandboxPolicy: null,
        sandboxSettings: null,
        sandboxSharedWith: null,
        buildLimits: null,
        runLimits: null,
        voice: null,
        acceptsBotRequests: null,
        suggestRules: null,
        initiativeAllowed: null,
        approvalLevel: null,
        simliFaceId: null,
        talkingAvatarId: null,
    }
}

function blank(body: UpdateBotRequest): boolean {
    return Object.values(body).every((value) => value == null)
}

function changed<K extends keyof BotDefinition>(saved: BotDefinition, merged: BotDefinition, key: K): boolean {
    return !same(saved[key], merged[key])
}

function reachPolicy(policy: string): number {
    if (policy === 'none') return 0
    if (policy === 'private') return 1
    if (policy === 'subtree') return 2
    return 3
}

function reachNetwork(network: string): number {
    if (network === 'off') return 0
    if (network === 'allowlist') return 1
    return 2
}

function legacyStem(name: string): string {
    let value = ''
    for (const letter of name.trim().toLowerCase()) {
        value += (letter >= 'a' && letter <= 'z') || (letter >= '0' && letter <= '9') ? letter : '-'
    }
    return cutStem(value.replace(/^-+|-+$/g, ''))
}

function cutStem(value: string): string {
    if (!value) return 'bot'
    const cut = value.slice(0, handleLimit - stemRoom).replace(/^-+|-+$/g, '')
    return cut || 'bot'
}

function made(handle: string, from: string): boolean {
    if (handle === from) return true
    const prefix = `${from}-`
    if (!handle.startsWith(prefix)) return false
    const suffix = handle.slice(prefix.length)
    if (!/^[0-9]+$/.test(suffix)) return false
    return Number(suffix) >= 2
}

function readAvatar(value: unknown): Avatar {
    const record = objectOf(value, 'avatar')
    const character = readCharacter(record.character)
    return {
        ...(character && { character }),
        emoji: optionalText(record, 'emoji'),
        fileId: optionalText(record, 'fileId'),
        sheetFileId: optionalText(record, 'sheetFileId'),
        sheet: record.sheet == null ? null : readSheet(record.sheet),
        liveFace: bool(record, 'liveFace', false),
    }
}

function readSheet(value: unknown): SpriteSheet {
    const record = objectOf(value, 'sheet')
    const states: Record<string, SpriteFrame[]> = {}
    const source = isRecord(record.states) ? record.states : {}
    for (const [name, frames] of Object.entries(source)) {
        if (!Array.isArray(frames)) throw unreadable('sheet')
        states[name] = frames.map((frame) => {
            const item = objectOf(frame, 'sheet')
            return {
                frame: requiredWhole(item, 'frame'),
                milliseconds: requiredWhole(item, 'milliseconds'),
                x: decimal(item.x) ?? 0,
                y: decimal(item.y) ?? 0,
                turn: decimal(item.turn) ?? 0,
                zoom: item.zoom == null ? 1 : decimal(item.zoom) ?? 1,
            }
        })
    }
    return { frameWidth: requiredWhole(record, 'frameWidth'), frameHeight: requiredWhole(record, 'frameHeight'), states }
}

function readImageReader(value: unknown): ModelFallback {
    const reader = objectOf(value, 'imageReader')
    return { connectionId: text(reader, 'connectionId'), model: text(reader, 'model') }
}

function readModel(value: unknown): ModelSettings {
    const record = objectOf(value, 'modelSettings')
    const fallbacks = Array.isArray(record.fallbacks) ? record.fallbacks : []
    return {
        ...(record.imageReader != null && { imageReader: readImageReader(record.imageReader) }),
        temperature: record.temperature == null ? null : decimal(record.temperature),
        maxOutputTokens: optionalWhole(record, 'maxOutputTokens'),
        reasoningEffort: optionalText(record, 'reasoningEffort'),
        webSearch: text(record, 'webSearch'),
        structuredOutput: bool(record, 'structuredOutput', false),
        fallbacks: fallbacks.map((item) => {
            const fallback = objectOf(item, 'fallbacks')
            return { connectionId: text(fallback, 'connectionId'), model: text(fallback, 'model') }
        }),
        useSpaceFallbacks: bool(record, 'useSpaceFallbacks', true),
    }
}

function readCompaction(word: string): string {
    if (word === 'sliding_window' || word === 'truncation') return 'sliding_window'
    if (word === 'summarization' || word === 'none' || word === 'tool_results') return 'summarization'
    return word
}

function readMemory(value: unknown): MemorySettings {
    const record = objectOf(value, 'memorySettings')
    return {
        enabled: bool(record, 'enabled', false),
        compaction: readCompaction(text(record, 'compaction')),
        compactAtTokens: optionalWhole(record, 'compactAtTokens'),
        compactAtPercent: optionalWhole(record, 'compactAtPercent'),
        keepRecentMessages: optionalWhole(record, 'keepRecentMessages'),
        maxNoteCharacters: optionalWhole(record, 'maxNoteCharacters'),
        maxNotesCharacters: optionalWhole(record, 'maxNotesCharacters'),
        ...('maxSearchResults' in record && { maxSearchResults: optionalWhole(record, 'maxSearchResults') }),
        ...('maxSearchCharacters' in record && { maxSearchCharacters: optionalWhole(record, 'maxSearchCharacters') }),
        ...(typeof record.useMemoryService === 'boolean' && { useMemoryService: record.useMemoryService }),
        ...('skillReviewMinutes' in record && { skillReviewMinutes: optionalWhole(record, 'skillReviewMinutes') }),
        ...('skillReviewTurns' in record && { skillReviewTurns: optionalWhole(record, 'skillReviewTurns') }),
    }
}

function readSandbox(value: unknown): SandboxSettings {
    const record = objectOf(value, 'sandboxSettings')
    return {
        network: text(record, 'network'),
        allowedHosts: strings(record, 'allowedHosts'),
        idleTimeoutMinutes: optionalWhole(record, 'idleTimeoutMinutes'),
        desktop: bool(record, 'desktop', false),
        screenReader: record.screenReader == null ? null : readReader(record.screenReader),
        size: optionalText(record, 'size'),
        cpu: optionalWhole(record, 'cpu'),
        memoryMb: optionalWhole(record, 'memoryMb'),
    }
}

function readReader(value: unknown): ScreenReader {
    const record = objectOf(value, 'screenReader')
    return { modelConnectionId: text(record, 'modelConnectionId'), model: text(record, 'model') }
}

function readRuns(value: unknown): RunLimits {
    const record = objectOf(value, 'runLimits')
    return {
        maxSteps: optionalWhole(record, 'maxSteps'),
        maxTokens: optionalWhole(record, 'maxTokens'),
        maxDelegations: optionalWhole(record, 'maxDelegations'),
        maxJudgedChecks: optionalWhole(record, 'maxJudgedChecks'),
    }
}

function readVoice(value: unknown): BotVoice {
    const record = objectOf(value, 'voice')
    return {
        speak: record.speak == null ? null : readChoice(record.speak),
        live: record.live == null ? null : readChoice(record.live),
    }
}

function readChoice(value: unknown): VoiceChoice {
    const record = objectOf(value, 'voice')
    return { connectionId: text(record, 'connectionId'), model: text(record, 'model'), voice: optionalText(record, 'voice') }
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function optionalText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    if (value == null) return null
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function bool(record: Record<string, unknown>, field: string, fallback: boolean): boolean {
    const value = record[field]
    if (value == null) return fallback
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function strings(record: Record<string, unknown>, field: string): string[] {
    const value = record[field]
    if (value == null) return []
    if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) throw unreadable(field)
    return value
}

function requiredWhole(record: Record<string, unknown>, field: string): number {
    const value = optionalWhole(record, field)
    if (value == null) throw unreadable(field)
    return value
}

function optionalWhole(record: Record<string, unknown>, field: string): number | null {
    if (!(field in record) || record[field] == null) return null
    const value = optionalNumber(record[field])
    if (value == null || !Number.isInteger(value)) throw unreadable(field)
    return value
}

function optionalNumber(value: unknown): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number') return Number.isFinite(value) ? value : null
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    return null
}

function editedDecimal(value: unknown): number | null {
    if (value == null || value === '') return null
    const number = decimal(value)
    if (number === null || !Number.isFinite(number)) throw new DefinitionProblem('Enter a temperature from 0 to 2.')
    return number
}

function editedWhole(value: unknown): number | null {
    if (value == null || value === '') return null
    const number = optionalNumber(value)
    if (number == null) throw new DefinitionProblem('Enter a whole number from 1 to 1,000,000 tokens.')
    return number
}

function decimal(value: unknown): number | null {
    if (value == null || value === '') return null
    if (typeof value === 'number') return Number.isFinite(value) ? value : Number.NaN
    if (typeof value !== 'string') return Number.NaN
    const number = Number(value.trim().replace(',', '.'))
    return Number.isFinite(number) ? number : Number.NaN
}

function unique(values: string[]): string[] {
    return [...new Set(values)].sort()
}

function emptyToNull(value: string): string | null {
    return value.length === 0 ? null : value
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s bot could not be read (${field}).`)
}

function same(left: unknown, right: unknown): boolean {
    return canonical(left) === canonical(right)
}

function canonical(value: unknown): string {
    return JSON.stringify(order(value))
}

function order(value: unknown): unknown {
    if (Array.isArray(value)) return value.map(order)
    if (!value || typeof value !== 'object') return value
    const result: Record<string, unknown> = {}
    for (const key of Object.keys(value as Record<string, unknown>).sort()) {
        const item = (value as Record<string, unknown>)[key]
        if (item !== undefined) result[key] = order(item)
    }
    return result
}

function copy<T>(value: T): T {
    return JSON.parse(JSON.stringify(value)) as T
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}
