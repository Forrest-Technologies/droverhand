// Shared TypeScript transport for bots.initiative:
// GetPersonInitiative, SetPersonInitiative, PausePersonInitiative, SetInitiativeLead, WatchSource, GetPersonPlan,
// GetLeadActivity, AddPersonPlanEntry, ChangePersonPlanEntry, FinishPersonPlanEntry and RemovePersonPlanEntry.
//
// Nothing is retried. A change to part of the settings or of a plan entry reads the current one
// first, so untouched fields survive, then writes once. The server decides who may do what.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { activityQuery, readActivity } from './leadActivity.ts'
import { ApiError } from './http.ts'
import {
    addPlanBodyOf,
    type BotPlanEntry,
    changePlanBodyOf,
    dropsChangeFeed,
    initiativeBodyOf,
    initiativeBotIdOf,
    initiativeChangesOf,
    pausedOf,
    planEditOf,
    planEntryIdOf,
    readBotInitiative,
    readBotPlan,
    readBotPlanEntry,
    requireInitiativeConfirmed,
    timeZoneOf,
    watchedOf,
} from './botInitiative.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const botInitiativeActions = [
    'botInitiative',
    'setBotInitiative',
    'pauseBotInitiative',
    'setInitiativeLead',
    'watchSource',
    'leadActivity',
    'finishPlanEntry',
    'botPlan',
    'addBotPlanEntry',
    'changeBotPlanEntry',
    'removeBotPlanEntry',
] as const

export async function handleBotInitiative(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
    if (!botInitiativeActions.some((name) => name === action)) {
        throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
    }
    if (!http.spaceId) throw new Error('Choose a space first.')
    const mine = `/api/spaces/${encodeURIComponent(http.spaceId)}/me`
    const initiative = `${mine}/initiative`
    const plan = `${mine}/plan`

    if (action === 'leadActivity') {
        return readActivity(await call(http, 'GET', initiative + '/activity' + activityQuery(args)))
    }
    if (action === 'botInitiative') {
        const zone = encodeURIComponent(timeZoneOf(args))
        return readBotInitiative(await call(http, 'GET', `${initiative}?zone=${zone}`))
    }
    if (action === 'setBotInitiative') {
        const zone = encodeURIComponent(timeZoneOf(args))
        const changes = initiativeChangesOf(args)
        const current = readBotInitiative(await call(http, 'GET', `${initiative}?zone=${zone}`))
        if (args.reviewed && JSON.stringify(args.reviewed) !== JSON.stringify(initiativeBodyOf(current, {}))) {
            throw new ApiError(409, 'Your settings changed. Reload before editing again.')
        }
        if (dropsChangeFeed(current, changes)) {
            requireInitiativeConfirmed(args, 'Confirm removing the change feed first.')
        }
        return readBotInitiative(await call(http, 'PUT', initiative, initiativeBodyOf(current, changes)))
    }
    if (action === 'pauseBotInitiative') {
        const body = { paused: pausedOf(args), timeZone: timeZoneOf(args) }
        return readBotInitiative(await call(http, 'PUT', `${initiative}/pause`, body))
    }
    if (action === 'setInitiativeLead') {
        const body = { botId: initiativeBotIdOf(args), timeZone: timeZoneOf(args) }
        return readBotInitiative(await call(http, 'PUT', `${initiative}/lead`, body))
    }
    if (action === 'watchSource') {
        const { kind, on } = watchedOf(args)
        return readBotInitiative(
            await call(http, 'PUT', `${initiative}/watched/${kind}`, { on, timeZone: timeZoneOf(args) }),
        )
    }
    if (action === 'botPlan') {
        return readBotPlan(await call(http, 'GET', plan))
    }
    if (action === 'addBotPlanEntry') {
        return readBotPlanEntry(await call(http, 'POST', plan, addPlanBodyOf(args)))
    }
    const entryId = planEntryIdOf(args)
    const entry = `${plan}/${encodeURIComponent(entryId)}`
    if (action === 'finishPlanEntry') {
        requireInitiativeConfirmed(args, 'Confirm marking this item done.')
        if (args.reviewed) checkEntry(find(readBotPlan(await call(http, 'GET', plan)), entryId), args.reviewed)
        await call(http, 'POST', entry + '/done')
        return
    }
    if (action === 'changeBotPlanEntry') {
        const edit = planEditOf(args)
        const current = find(readBotPlan(await call(http, 'GET', plan)), entryId)
        checkEntry(current, args.reviewed)
        return readBotPlanEntry(await call(http, 'PUT', entry, changePlanBodyOf(current, edit)))
    }
    requireInitiativeConfirmed(args, 'Confirm removing this plan entry first.')
    if (args.reviewed) checkEntry(find(readBotPlan(await call(http, 'GET', plan)), entryId), args.reviewed)
    await call(http, 'DELETE', entry)
    return undefined
}

function checkEntry(current: BotPlanEntry, reviewed: unknown) {
    if (reviewed && JSON.stringify(current) !== JSON.stringify(reviewed)) {
        throw new ApiError(409, 'This entry changed. Reload the plan before editing again.')
    }
}

function find(entries: BotPlanEntry[], entryId: string): BotPlanEntry {
    const found = entries.find((entry) => entry.id.toLowerCase() === entryId.toLowerCase())
    if (!found) throw new ApiError(404, 'That plan entry is no longer there. Reload the plan.')
    return found
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, method)
    }
}

function safely(error: unknown, method: string): ApiError {
    const status = error instanceof ApiError ? error.status : 0
    // The server writes its 400 sentences for the person, including the plan's size limits.
    if (error instanceof ApiError && status === 400) return error
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 403) return new ApiError(403, 'You don’t have access to initiative in this space.')
    if (status === 404) return new ApiError(404, 'That bot, plan entry, or space is no longer available.')
    if (status === 0 || status >= 500) {
        return new ApiError(
            status,
            method === 'GET'
                ? 'Couldn’t load from the server. Try again.'
                : 'Couldn’t confirm the change. Reload before trying again.',
        )
    }
    return new ApiError(status, 'The server refused the request.')
}
