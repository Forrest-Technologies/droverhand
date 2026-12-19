// Contract v1 per-bot speak/live voice overrides and live-avatar face IDs.
// A null voice slot follows the space. PUT sends only the changed voice or face fields; every other
// definition part stays null so the server keeps it. Provider keys never appear on these shapes.
//
// UI binding (screens are not wired here):
// - botVoice: load speak/live overrides, inherited flags, and space speak/live options.
// - listVoices: { model, connectionId? } -> [{ id, name }]. Omit connectionId for the server's own speech.
// - setBotVoice: { bot, speak?, live?, previous? }. A slot set to null returns that slot to the space.
// - resetBotVoice: { bot, slot?: 'speak' | 'live' | 'both', previous? }. Default both.
// - botAvatar: stored simliFaceId / talkingAvatarId, liveFace, and provider available/connected.
// - listSimliFaces: Simli account faces. Talking Avatar has no list route; the person pastes an ID.
// - setBotAvatar: { bot, provider?: 'simli' | 'talking' | 'none', simliFaceId?, talkingAvatarId?, previous? }.
//   Empty string or provider 'none' clears. Setting one provider clears the other.
// Samples (POST /voice/speak, POST /voice/live-sample) are audio streams and stay unmapped.

import { DefinitionProblem, StaleDefinition, readBotDetail, type BotDefinition, type VoiceChoice } from './botDefinition.ts'
import { readVoiceOptions, type VoiceOptions, type VoiceSlot } from './voiceOptions.ts'

export { StaleDefinition }

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const talkingPattern = /^[A-Za-z0-9_-]{1,100}$/
const modelLimit = 200
const voiceLimit = 200

export class BotVoiceProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'BotVoiceProblem'
    }
}

export type VoiceOption = { id: string; name: string }

export type BotVoiceSlots = { speak: VoiceChoice | null; live: VoiceChoice | null }

export type BotVoiceView = {
    bot: string
    speak: VoiceChoice | null
    live: VoiceChoice | null
    inherited: { speak: boolean; live: boolean }
    options: { speak: VoiceSlot; live: VoiceSlot }
}

export type AvatarProvider = { available: boolean; connected: boolean }

export type SimliFace = { id: string; name: string }

export type BotAvatarView = {
    bot: string
    simliFaceId: string | null
    talkingAvatarId: string | null
    liveFace: boolean
    provider: 'simli' | 'talking' | null
    simli: AvatarProvider
    talkingAvatar: AvatarProvider
}

export type DefinitionWrite = {
    name: null
    handle: null
    handleFollowsName: null
    avatar: null
    descriptionForBots: null
    instructions: null
    ignoresSpaceInstructions: null
    modelConnectionId: null
    model: null
    modelSettings: null
    memorySettings: null
    sandboxPolicy: null
    sandboxSettings: null
    sandboxSharedWith: null
    buildLimits: null
    runLimits: null
    voice: BotVoiceSlots | null
    acceptsBotRequests: null
    suggestRules: null
    initiativeAllowed: null
    approvalLevel: null
    simliFaceId: string | null
    talkingAvatarId: string | null
}

export function botIdOf(args: Record<string, unknown>): string {
    const value = args.bot
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new BotVoiceProblem('Choose a bot of this space.')
    }
    return value
}

export function modelOf(args: Record<string, unknown>): string {
    const value = typeof args.model === 'string' ? args.model.trim() : ''
    if (!value || value.length > modelLimit) throw new BotVoiceProblem('Choose a speech model.')
    return value
}

export function connectionIdOf(args: Record<string, unknown>): string | null {
    if (!('connectionId' in args) || args.connectionId == null || args.connectionId === '') return null
    if (typeof args.connectionId !== 'string' || !uuidPattern.test(args.connectionId) || args.connectionId === emptyId) {
        throw new BotVoiceProblem('Choose a model connection of this space.')
    }
    return args.connectionId
}

export function voicesPath(spaceId: string, model: string, connectionId: string | null): string {
    const query = `model=${encodeURIComponent(model)}${connectionId ? `&connectionId=${encodeURIComponent(connectionId)}` : ''}`
    return `/api/spaces/${encodeURIComponent(spaceId)}/voice/voices?${query}`
}

export function readVoiceList(value: unknown): VoiceOption[] {
    if (!Array.isArray(value)) throw unreadable('voices')
    return value.map((item) => {
        const record = objectOf(item, 'voice')
        return { id: text(record, 'id', 'voice'), name: text(record, 'name', 'voice') }
    })
}

export function readProvider(value: unknown, field: string): AvatarProvider {
    const record = objectOf(value, field)
    if (typeof record.available !== 'boolean' || typeof record.connected !== 'boolean') throw unreadable(field)
    if ('apiKey' in record || 'key' in record || 'secret' in record) throw unreadable(field)
    return { available: record.available, connected: record.connected }
}

export function readSimliFaces(value: unknown): SimliFace[] {
    if (!Array.isArray(value)) throw unreadable('faces')
    return value.map((item) => {
        const record = objectOf(item, 'face')
        const id = text(record, 'id', 'face')
        if (!uuidPattern.test(id) || id === emptyId) throw unreadable('face')
        return { id, name: text(record, 'name', 'face') }
    })
}

export function slotsOf(bot: BotDefinition): BotVoiceSlots {
    return {
        speak: bot.voice?.speak ? copyChoice(bot.voice.speak) : null,
        live: bot.voice?.live ? copyChoice(bot.voice.live) : null,
    }
}

export function voiceView(bot: BotDefinition, options: VoiceOptions): BotVoiceView {
    const slots = slotsOf(bot)
    return {
        bot: bot.id,
        speak: slots.speak,
        live: slots.live,
        inherited: { speak: slots.speak === null, live: slots.live === null },
        options: { speak: options.speak, live: options.live },
    }
}

export function avatarView(bot: BotDefinition, simli: AvatarProvider, talkingAvatar: AvatarProvider): BotAvatarView {
    const provider = bot.simliFaceId ? 'simli' : bot.talkingAvatarId ? 'talking' : null
    return {
        bot: bot.id,
        simliFaceId: bot.simliFaceId,
        talkingAvatarId: bot.talkingAvatarId,
        liveFace: bot.avatar.liveFace,
        provider,
        simli,
        talkingAvatar,
    }
}

export function readDefinition(value: unknown): BotDefinition {
    return readBotDetail(value)
}

export function readOptions(value: unknown): VoiceOptions {
    return readVoiceOptions(value)
}

export function choiceOf(value: unknown, slot: string): VoiceChoice | null {
    if (value == null) return null
    if (typeof value !== 'object' || Array.isArray(value)) throw new BotVoiceProblem(`Choose a ${slot} voice, or leave it on the space.`)
    const record = value as Record<string, unknown>
    const connectionId = typeof record.connectionId === 'string' ? record.connectionId : ''
    if (!uuidPattern.test(connectionId) || connectionId === emptyId) {
        throw new BotVoiceProblem('Choose a model connection of this space.')
    }
    const model = typeof record.model === 'string' ? record.model.trim() : ''
    if (!model || model.length > modelLimit) {
        throw new BotVoiceProblem("Choose a model for the bot's voice, or let it use the space's.")
    }
    const voice = voiceName(record.voice)
    return { connectionId, model, voice }
}

export function nextSlots(saved: BotVoiceSlots, args: Record<string, unknown>): BotVoiceSlots {
    if (!('speak' in args) && !('live' in args)) {
        throw new BotVoiceProblem('Choose a speak or live voice, or reset the bot to the space.')
    }
    return {
        speak: 'speak' in args ? choiceOf(args.speak, 'speak') : saved.speak,
        live: 'live' in args ? choiceOf(args.live, 'live') : saved.live,
    }
}

export function resetSlots(saved: BotVoiceSlots, args: Record<string, unknown>): BotVoiceSlots {
    const slot = args.slot == null || args.slot === '' || args.slot === 'both' ? 'both' : args.slot
    if (slot !== 'speak' && slot !== 'live' && slot !== 'both') {
        throw new BotVoiceProblem('Reset speak, live, or both to the space voice.')
    }
    return {
        speak: slot === 'live' ? saved.speak : null,
        live: slot === 'speak' ? saved.live : null,
    }
}

export function previousSlots(args: Record<string, unknown>): BotVoiceSlots | undefined {
    if (!('previous' in args) || args.previous == null) return undefined
    if (typeof args.previous !== 'object' || Array.isArray(args.previous)) {
        throw new BotVoiceProblem('The previous voice could not be read.')
    }
    const record = args.previous as Record<string, unknown>
    return {
        speak: 'speak' in record ? choiceOf(record.speak, 'speak') : null,
        live: 'live' in record ? choiceOf(record.live, 'live') : null,
    }
}

export function staleVoice(current: BotVoiceSlots, previous: BotVoiceSlots | undefined, next: BotVoiceSlots): string[] {
    if (!previous) return []
    const fields: string[] = []
    if (!same(previous.speak, current.speak) && !same(current.speak, next.speak)) fields.push('speak')
    if (!same(previous.live, current.live) && !same(current.live, next.live)) fields.push('live')
    return fields
}

export function voiceWrite(slots: BotVoiceSlots): DefinitionWrite {
    const voice = slots.speak === null && slots.live === null ? { speak: null, live: null } : slots
    return { ...keptDefinition(), voice }
}

export function avatarWrite(args: Record<string, unknown>, saved: BotDefinition): DefinitionWrite {
    const next = nextAvatar(args, saved)
    return {
        ...keptDefinition(),
        simliFaceId: next.simliFaceId === saved.simliFaceId ? null : (next.simliFaceId ?? ''),
        talkingAvatarId: next.talkingAvatarId === saved.talkingAvatarId ? null : (next.talkingAvatarId ?? ''),
    }
}

export function nextAvatar(
    args: Record<string, unknown>,
    saved: BotDefinition,
): { simliFaceId: string | null; talkingAvatarId: string | null } {
    const provider = args.provider
    if (provider === 'none') return { simliFaceId: null, talkingAvatarId: null }
    if (provider === 'simli') {
        const simliFaceId = simliId(args.simliFaceId ?? saved.simliFaceId)
        if (!simliFaceId) throw new BotVoiceProblem('Paste the face ID from Simli, or leave it empty.')
        return { simliFaceId, talkingAvatarId: null }
    }
    if (provider === 'talking') {
        const talkingAvatarId = talkingId(args.talkingAvatarId ?? saved.talkingAvatarId)
        if (!talkingAvatarId) throw new BotVoiceProblem('Enter a Talking Avatar ID, such as ava4, or leave it empty.')
        return { simliFaceId: null, talkingAvatarId }
    }
    if (provider != null && provider !== '') {
        throw new BotVoiceProblem('Choose Simli, Talking Avatar, or no live avatar.')
    }
    let simliFaceId = saved.simliFaceId
    let talkingAvatarId = saved.talkingAvatarId
    if ('simliFaceId' in args) simliFaceId = simliId(args.simliFaceId)
    if ('talkingAvatarId' in args) talkingAvatarId = talkingId(args.talkingAvatarId)
    if (!('simliFaceId' in args) && !('talkingAvatarId' in args)) {
        throw new BotVoiceProblem('Choose a live avatar face, or clear it.')
    }
    if (simliFaceId && talkingAvatarId) {
        if ('simliFaceId' in args && simliFaceId) talkingAvatarId = null
        else if ('talkingAvatarId' in args && talkingAvatarId) simliFaceId = null
    }
    return { simliFaceId, talkingAvatarId }
}

export function previousAvatar(args: Record<string, unknown>): { simliFaceId: string | null; talkingAvatarId: string | null } | undefined {
    if (!('previous' in args) || args.previous == null) return undefined
    if (typeof args.previous !== 'object' || Array.isArray(args.previous)) {
        throw new BotVoiceProblem('The previous live avatar could not be read.')
    }
    const record = args.previous as Record<string, unknown>
    return {
        simliFaceId: record.simliFaceId == null || record.simliFaceId === '' ? null : simliId(record.simliFaceId),
        talkingAvatarId:
            record.talkingAvatarId == null || record.talkingAvatarId === '' ? null : talkingId(record.talkingAvatarId),
    }
}

export function staleAvatar(
    current: { simliFaceId: string | null; talkingAvatarId: string | null },
    previous: { simliFaceId: string | null; talkingAvatarId: string | null } | undefined,
    next: { simliFaceId: string | null; talkingAvatarId: string | null },
): string[] {
    if (!previous) return []
    const fields: string[] = []
    if (previous.simliFaceId !== current.simliFaceId && current.simliFaceId !== next.simliFaceId) fields.push('simliFaceId')
    if (previous.talkingAvatarId !== current.talkingAvatarId && current.talkingAvatarId !== next.talkingAvatarId) {
        fields.push('talkingAvatarId')
    }
    return fields
}

export function sameSlots(left: BotVoiceSlots, right: BotVoiceSlots): boolean {
    return same(left.speak, right.speak) && same(left.live, right.live)
}

export function blankWrite(body: DefinitionWrite): boolean {
    return body.voice == null && body.simliFaceId == null && body.talkingAvatarId == null
}

function keptDefinition(): DefinitionWrite {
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

function simliId(value: unknown): string | null {
    if (value == null) return null
    if (typeof value !== 'string') throw new BotVoiceProblem('Paste the face ID from Simli, or leave it empty.')
    const face = value.trim()
    if (!face) return null
    if (face === emptyId || !uuidPattern.test(face)) throw new BotVoiceProblem('Paste the face ID from Simli, or leave it empty.')
    return face
}

function talkingId(value: unknown): string | null {
    if (value == null) return null
    if (typeof value !== 'string') throw new BotVoiceProblem('Enter a Talking Avatar ID, such as ava4, or leave it empty.')
    const id = value.trim()
    if (!id) return null
    if (!talkingPattern.test(id)) throw new BotVoiceProblem('Enter a Talking Avatar ID, such as ava4, or leave it empty.')
    return id
}

function voiceName(value: unknown): string | null {
    if (value == null || value === '') return null
    if (typeof value !== 'string') throw new BotVoiceProblem('That is not a voice name.')
    const voice = value.trim()
    if (!voice) return null
    if (voice.length > voiceLimit || [...voice].some((letter) => letter < ' ' || letter === '\u007f')) {
        throw new BotVoiceProblem('That is not a voice name.')
    }
    return voice
}

function copyChoice(choice: VoiceChoice): VoiceChoice {
    return { connectionId: choice.connectionId, model: choice.model, voice: choice.voice }
}

function same(left: unknown, right: unknown): boolean {
    return JSON.stringify(left) === JSON.stringify(right)
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, name: string, field: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function unreadable(field: string): DefinitionProblem {
    return new DefinitionProblem(`The server’s ${field} could not be read.`)
}
