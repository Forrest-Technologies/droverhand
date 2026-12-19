import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { StaleDefinition } from './botDefinition.ts'
import {
    BotVoiceProblem,
    avatarView,
    avatarWrite,
    blankWrite,
    botIdOf,
    connectionIdOf,
    modelOf,
    nextAvatar,
    nextSlots,
    previousAvatar,
    previousSlots,
    readDefinition,
    readOptions,
    readProvider,
    readSimliFaces,
    readVoiceList,
    resetSlots,
    sameSlots,
    slotsOf,
    staleAvatar,
    staleVoice,
    voiceView,
    voiceWrite,
    voicesPath,
} from './botVoice.ts'

export const botVoiceActions = [
    'botVoice',
    'listVoices',
    'setBotVoice',
    'resetBotVoice',
    'botAvatar',
    'listSimliFaces',
    'setBotAvatar',
] as const

export async function handleBotVoice(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'botVoice') return loadVoice(http, botIdOf(args))
    if (action === 'listVoices') {
        const model = modelOf(args)
        const connectionId = connectionIdOf(args)
        return readVoiceList(await call(http, 'GET', voicesPath(http.spaceId, model, connectionId)))
    }
    if (action === 'setBotVoice') return saveVoice(http, botIdOf(args), args, 'set')
    if (action === 'resetBotVoice') return saveVoice(http, botIdOf(args), args, 'reset')
    if (action === 'botAvatar') return loadAvatar(http, botIdOf(args))
    if (action === 'listSimliFaces') return readSimliFaces(await call(http, 'GET', spacePath(http, '/voice/simli/faces')))
    if (action === 'setBotAvatar') return saveAvatar(http, botIdOf(args), args)
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function loadVoice(http: ScopedHttp, botId: string) {
    const [definition, options] = await Promise.all([
        call(http, 'GET', botPath(http, botId)),
        call(http, 'GET', spacePath(http, '/voice/options')),
    ])
    return voiceView(readDefinition(definition), readOptions(options))
}

async function saveVoice(http: ScopedHttp, botId: string, args: Record<string, unknown>, mode: 'set' | 'reset') {
    const current = readDefinition(await call(http, 'GET', botPath(http, botId)))
    if (current.id !== botId) throw new BotVoiceProblem('The draft belongs to another bot.')
    const saved = slotsOf(current)
    const next = mode === 'reset' ? resetSlots(saved, args) : nextSlots(saved, args)
    const fields = staleVoice(saved, previousSlots(args), next)
    if (fields.length > 0) throw new StaleDefinition(fields)
    if (sameSlots(saved, next)) return loadVoice(http, botId)
    const written = readDefinition(await call(http, 'PUT', botPath(http, botId), voiceWrite(next)))
    return voiceView(written, readOptions(await call(http, 'GET', spacePath(http, '/voice/options'))))
}

async function loadAvatar(http: ScopedHttp, botId: string) {
    const [definition, simli, talkingAvatar] = await Promise.all([
        call(http, 'GET', botPath(http, botId)),
        call(http, 'GET', spacePath(http, '/voice/simli')),
        call(http, 'GET', spacePath(http, '/voice/talking-avatar')),
    ])
    return avatarView(readDefinition(definition), readProvider(simli, 'simli'), readProvider(talkingAvatar, 'talking avatar'))
}

async function saveAvatar(http: ScopedHttp, botId: string, args: Record<string, unknown>) {
    const current = readDefinition(await call(http, 'GET', botPath(http, botId)))
    if (current.id !== botId) throw new BotVoiceProblem('The draft belongs to another bot.')
    const next = nextAvatar(args, current)
    const fields = staleAvatar(
        { simliFaceId: current.simliFaceId, talkingAvatarId: current.talkingAvatarId },
        previousAvatar(args),
        next,
    )
    if (fields.length > 0) throw new StaleDefinition(fields)
    const body = avatarWrite(args, current)
    if (blankWrite(body)) return loadAvatar(http, botId)
    await call(http, 'PUT', botPath(http, botId), body)
    return loadAvatar(http, botId)
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}

function botPath(http: ScopedHttp, botId: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}/definition`
}
