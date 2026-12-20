import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    BotDefaultsProblem,
    BotDefaultsUnconfirmed,
    editsOf,
    mergeBotDefaults,
    readBotDefaults,
    readBotDefaultsChanges,
    readBotDefaultsPreview,
    readBotDefaultsState,
    settingOf,
} from './botDefaults.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const botDefaultsActions = [
    'botDefaults',
    'setBotDefaults',
    'applyBotDefaults',
    'previewBotDefaults',
    'previewBotDefaultsSave',
] as const

/** Everything but the read. Only owners and admins of the space may use these, previews included. */
export const botDefaultsAdminActions = botDefaultsActions.filter((name) => name !== 'botDefaults')

export async function handleBotDefaults(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'botDefaults') {
        return readBotDefaultsState(await call(http, action, 'GET', ''))
    }
    if (action === 'previewBotDefaults') {
        const setting = settingOf(args.setting)
        return readBotDefaultsPreview(await call(http, action, 'GET', `/apply/${setting}`), setting)
    }
    if (action === 'applyBotDefaults') {
        const setting = settingOf(args.setting)
        const fingerprint = confirmedFingerprint(args)
        if (!fingerprint) throw new BotDefaultsProblem('Review the bots this would change first.')
        return readBotDefaultsChanges(await call(http, action, 'POST', '/apply', { setting, fingerprint }, setting))
    }
    if (action === 'previewBotDefaultsSave') {
        const defaults = await proposed(http, action, args)
        return readBotDefaultsPreview(await call(http, action, 'POST', '/preview', defaults), 'lock')
    }
    if (action === 'setBotDefaults') {
        // With no fingerprint the server saves only when no bot would change.
        const fingerprint = confirmedFingerprint(args)
        const defaults = await proposed(http, action, args)
        return readBotDefaultsState(await call(http, action, 'PUT', '', { defaults, fingerprint }, 'lock'))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function proposed(http: ScopedHttp, action: string, args: Record<string, unknown>) {
    const edits = editsOf(args.edits)
    if (!args.previous) throw new BotDefaultsProblem('Load the defaults before changing them.')
    const previous = readBotDefaults(args.previous)
    const value = await call(http, action, 'GET', '')
    const state = readBotDefaultsState(value)
    // A field this client does not know yet goes back as it came: leaving it out would reset it.
    const held = (value as { defaults: Record<string, unknown> }).defaults
    return { ...held, ...mergeBotDefaults(state, previous, edits) }
}

/** A fingerprint counts only with the person's explicit yes, so a screen cannot pass one along by accident. */
function confirmedFingerprint(args: Record<string, unknown>): string | null {
    const fingerprint = args.fingerprint
    if (fingerprint === undefined || fingerprint === null) return null
    if (typeof fingerprint !== 'string' || !fingerprint || args.confirmed !== true) {
        throw new BotDefaultsProblem('Confirm the bots this would change first.')
    }
    return fingerprint
}

async function call(
    http: ScopedHttp,
    action: string,
    method: string,
    rest: string,
    body?: unknown,
    conflictSetting?: string,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/bot-defaults${rest}`
    try {
        return (await http.request(method, path, body)).value
    } catch (error) {
        if (!(error instanceof ApiError)) throw error
        if (error.status === 409 && conflictSetting && error.conflict !== undefined) {
            throw new BotDefaultsUnconfirmed(readBotDefaultsPreview(error.conflict, conflictSetting))
        }
        if (error.status === 403) {
            throw new ApiError(403, 'Only owners and admins of this space can change the bot defaults.')
        }
        if (error.status === 404) throw new ApiError(404, 'That space is no longer available.')
        throw error
    }
}
