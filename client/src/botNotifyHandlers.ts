// Shared TypeScript transport for bots.notify: GetBotNotify and SetBotNotify.
//
// The setting is the signed-in person's own choice about one bot. Each action sends one request
// with no automatic retries, and neither asks for, registers, or removes push permission.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf } from './botRoutines.ts'
import { ApiError } from './http.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const botNotifyActions = [
    'botNotify',
    'setBotNotify',
] as const

export type BotNotifyAction = (typeof botNotifyActions)[number]

/** Whether a bot may notify the signed-in person. On unless they turned it off. */
export type BotNotifySetting = { notifies: boolean }

export async function handleBotNotify(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<BotNotifySetting> {
    if (action === 'botNotify') return call(http, action, botIdOf(args))
    if (action === 'setBotNotify') {
        const botId = botIdOf(args)
        const notifies = args.notifies
        if (typeof notifies !== 'boolean') throw new Error('Choose whether this bot may notify you.')
        return call(http, action, botId, { notifies })
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(
    http: ScopedHttp,
    action: BotNotifyAction,
    botId: string,
    body?: BotNotifySetting,
): Promise<BotNotifySetting> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}/notify`
    try {
        const result = await http.request(body ? 'PUT' : 'GET', path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        const value = result.value as Partial<BotNotifySetting> | null | undefined
        // An unreadable answer to a write leaves the change unconfirmed, like no answer at all.
        if (typeof value?.notifies !== 'boolean') throw new ApiError(0, unanswered(action))
        return { notifies: value.notifies }
    } catch (error) {
        throw safely(error, action)
    }
}

function safely(error: unknown, action: BotNotifyAction): ApiError {
    const status = error instanceof ApiError ? error.status : 0
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 404) return new ApiError(404, 'That bot or space is no longer available.')
    if (status === 0 || status >= 500) return new ApiError(status, unanswered(action))
    return new ApiError(status, 'The server refused the request.')
}

function unanswered(action: BotNotifyAction): string {
    if (action === 'botNotify') return 'Couldn’t load this bot’s notification setting. Try again.'
    return 'Couldn’t confirm the change. Reload the setting before trying again.'
}
