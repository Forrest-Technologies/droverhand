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
    if (bot.avatar.character) projected.character = bot.avatar.character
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

export const beneathKeep = 'keep'
export const beneathRemove = 'remove'
export const unknownBeneath = 'Choose keep or remove for the bots beneath it.'

export type BeneathChoice = typeof beneathKeep | typeof beneathRemove

export type CrewPlace = {
    id: string
    name: string
    parentBotId: string | null
}

export type RemovePlan = {
    bot: CrewPlace
    beneath: BeneathChoice | null
    children: CrewPlace[]
    descendants: CrewPlace[]
}

export function beneathOf(args: Record<string, unknown>): BeneathChoice | null {
    if (!('beneath' in args) || args.beneath == null || args.beneath === '') return null
    if (args.beneath === beneathKeep || args.beneath === beneathRemove) return args.beneath
    throw new DefinitionProblem(unknownBeneath)
}

export function readCrewPlaces(value: unknown): CrewPlace[] {
    if (!Array.isArray(value)) throw new DefinitionProblem('The server’s bots could not be read.')
    return value.map(readCrewPlace)
}

export function childrenOf(bots: CrewPlace[], botId: string): CrewPlace[] {
    return bots.filter((bot) => bot.parentBotId === botId)
}

export function descendantsOf(bots: CrewPlace[], botId: string): CrewPlace[] {
    const found: CrewPlace[] = []
    const walk = (parentId: string) => {
        for (const child of childrenOf(bots, parentId)) {
            found.push(child)
            walk(child.id)
        }
    }
    walk(botId)
    return found
}

export function hasBotsBeneath(name: string, children: number): string {
    const count = children === 1 ? '1 bot' : `${children} bots`
    return `${name} has ${count} directly beneath it. Choose whether they are removed with it or kept and moved up.`
}

export function planRemove(bots: CrewPlace[], botId: string, beneath: BeneathChoice | null): RemovePlan {
    const bot = bots.find((item) => item.id === botId)
    if (!bot) throw new DefinitionProblem('That bot is gone.')
    const children = childrenOf(bots, botId)
    if (children.length > 0 && beneath == null) throw new DefinitionProblem(hasBotsBeneath(bot.name, children.length))
    return { bot, beneath, children, descendants: descendantsOf(bots, botId) }
}

export function removePath(beneath: BeneathChoice | null): string {
    return beneath ? `?beneath=${beneath}` : ''
}

function readCrewPlace(value: unknown): CrewPlace {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new DefinitionProblem('The server’s bots could not be read.')
    }
    const record = value as Record<string, unknown>
    if (typeof record.id !== 'string' || !uuidPattern.test(record.id) || record.id === emptyId) {
        throw new DefinitionProblem('The server’s bots could not be read.')
    }
    if (typeof record.name !== 'string' || !record.name) {
        throw new DefinitionProblem('The server’s bots could not be read.')
    }
    const parent = record.parentBotId
    if (parent != null && parent !== '' && (typeof parent !== 'string' || !uuidPattern.test(parent) || parent === emptyId)) {
        throw new DefinitionProblem('The server’s bots could not be read.')
    }
    return {
        id: record.id,
        name: record.name,
        parentBotId: typeof parent === 'string' && parent ? parent : null,
    }
}
