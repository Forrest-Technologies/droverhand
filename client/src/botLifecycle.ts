// Contract v1 bot lifecycle: pause, resume, move, and duplicate. Crew reads a Bot from duplicate
// and a status from pause or resume. Paths use the session space; ids in the request must be UUIDs.

import type { Bot } from './client.ts'
import { type BotDefinition, DefinitionProblem, readBotDetail } from './botDefinition.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export function botIdOf(args: Record<string, unknown>): string {
    const value = args.bot
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new DefinitionProblem('Choose a bot of this space.')
    }
    return value
}

export function parentIdOf(args: Record<string, unknown>): string | null {
    const value = 'parentBotId' in args ? args.parentBotId : args.parent
    if (value == null || value === '') return null
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new DefinitionProblem('Choose a parent bot of this space.')
    }
    return value
}

export function readLifecycleBot(value: unknown): BotDefinition {
    return readBotDetail(value)
}

export function toCrewBot(bot: BotDefinition): Bot {
    const projected: Bot = {
        id: bot.id,
        name: bot.name,
        handle: bot.handle,
        status: bot.status,
        model: bot.model,
    }
    if (bot.parentBotId) projected.parentBotId = bot.parentBotId
    if (bot.avatar.emoji) projected.emoji = bot.avatar.emoji
    if (bot.avatar.fileId) projected.fileId = bot.avatar.fileId
    if (bot.avatar.sheetFileId) projected.sheetFileId = bot.avatar.sheetFileId
    if (bot.avatar.liveFace) projected.liveFace = true
    if (bot.avatar.sheet) projected.sheet = bot.avatar.sheet
    if (bot.descriptionForBots) projected.purpose = bot.descriptionForBots
    return projected
}

export function statusOf(bot: BotDefinition): { status: string } {
    return { status: bot.status }
}
