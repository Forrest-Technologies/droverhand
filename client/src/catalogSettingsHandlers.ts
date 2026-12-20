// Shared TypeScript transport for models.catalog-settings:
// ListSpaceModels, SetModelFavorite, SetModelSettings, ClearModelSettings,
// SetModelVision, and SetModelVoice.
//
// Each action sends requests strictly bound to the active space with no automatic retries.
// SetModelSettings and partial/guarded SetModelVoice read the connection's catalog first so
// unedited settings are preserved and optional stale-snapshot checks fail before writing.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ApiError } from './http.ts'
import {
    StaleModelCatalogSettings,
    modelAbilityOverrideFields,
    modelPriceOverrideFields,
    catalogConnectionIdOf,
    catalogModelNameOf,
    checkStaleModelVision,
    mergeModelSettings,
    mergeModelVoice,
    modelSettingsEditsOf,
    modelVoiceEditsOf,
    previousCatalogEntryOf,
    readModelCatalogEntry,
    readModelCatalogList,
    readSpaceModelChoices,
    setModelFavoriteBodyOf,
    setModelVisionBodyOf,
} from './catalogSettings.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const catalogSettingsActions = [
    'spaceModels',
    'setModelFavorite',
    'setModelSettings',
    'clearModelSettings',
    'setModelVision',
    'setModelVoice',
] as const

export type CatalogSettingsAction = (typeof catalogSettingsActions)[number]

/** Admin-only catalog mutation actions. `spaceModels` and `setModelFavorite` are member-scoped. */
export const catalogSettingsAdminActions = [
    'setModelSettings',
    'clearModelSettings',
    'setModelVision',
    'setModelVoice',
] as const

const networkFailure = 'Couldn’t connect. Try again.'

export async function handleCatalogSettings(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
    if (action === 'spaceModels') {
        return readSpaceModelChoices(await call(http, action, 'GET', spacePath(http, '/models')))
    }
    if (action === 'setModelFavorite') {
        const body = setModelFavoriteBodyOf(args)
        await call(http, action, 'PUT', spacePath(http, '/model-favorites'), body)
        return undefined
    }
    if (action === 'setModelSettings') {
        const connectionId = catalogConnectionIdOf(args)
        const model = catalogModelNameOf(args.model)
        const edits = modelSettingsEditsOf(args)
        const previous = previousCatalogEntryOf(args.previous, model)
        const catalog = readModelCatalogList(
            await call(http, action, 'GET', connectionPath(http, connectionId, '/models')),
        )
        const current = catalog.entries.find((entry) => entry.model === model) ?? null
        if (previous && !current) {
            throw new ApiError(404, notFoundMessage(action))
        }
        const unknownOverrides = current
            ? (catalog.unknownByModel.get(current.model) ?? { capabilities: {}, pricing: {} })
            : { capabilities: {}, pricing: {} }
        const body = mergeModelSettings(model, current, previous, edits, unknownOverrides)
        return readModelCatalogEntry(
            await call(http, action, 'PUT', connectionPath(http, connectionId, '/model-settings'), body),
        )
    }
    if (action === 'clearModelSettings') {
        const connectionId = catalogConnectionIdOf(args)
        const model = catalogModelNameOf(args.model)
        const previous = previousCatalogEntryOf(args.previous, model)
        if (previous) {
            const catalog = readModelCatalogList(
                await call(http, action, 'GET', connectionPath(http, connectionId, '/models')),
            )
            const current = catalog.entries.find(entry => entry.model === model)
            if (!current) throw new ApiError(404, notFoundMessage(action))
            const known: readonly string[] = [...modelAbilityOverrideFields, ...modelPriceOverrideFields]
            const unknown = current.operatorSet.filter(field => !known.includes(field))
            if (unknown.length) throw new StaleModelCatalogSettings(unknown, current)
            mergeModelSettings(model, current, previous, { capabilities: null, pricing: null })
        }
        await call(
            http,
            action,
            'DELETE',
            connectionPath(http, connectionId, `/model-settings?model=${encodeURIComponent(model)}`),
        )
        return undefined
    }
    if (action === 'setModelVision') {
        const connectionId = catalogConnectionIdOf(args)
        const body = setModelVisionBodyOf(args)
        const previous = previousCatalogEntryOf(args.previous, body.model)
        if (previous) {
            const catalog = readModelCatalogList(
                await call(http, action, 'GET', connectionPath(http, connectionId, '/models')),
            )
            const current = catalog.entries.find((entry) => entry.model === body.model)
            if (!current) throw new ApiError(404, notFoundMessage(action))
            checkStaleModelVision(current, previous, body.readsImages)
        }
        return readModelCatalogEntry(
            await call(http, action, 'PUT', connectionPath(http, connectionId, '/models/vision'), body),
        )
    }
    if (action === 'setModelVoice') {
        const connectionId = catalogConnectionIdOf(args)
        const { model, edits, complete } = modelVoiceEditsOf(args)
        const previous = previousCatalogEntryOf(args.previous, model)
        if (complete && !previous) {
            const body = {
                model,
                speechToText: edits.speechToText as boolean,
                textToSpeech: edits.textToSpeech as boolean,
                realtimeVoice: edits.realtimeVoice as boolean,
            }
            return readModelCatalogEntry(
                await call(http, action, 'PUT', connectionPath(http, connectionId, '/models/voice'), body),
            )
        }
        const catalog = readModelCatalogList(
            await call(http, action, 'GET', connectionPath(http, connectionId, '/models')),
        )
        const current = catalog.entries.find((entry) => entry.model === model)
        if (!current) throw new ApiError(404, notFoundMessage(action))
        const body = mergeModelVoice(model, current, previous, edits)
        return readModelCatalogEntry(
            await call(http, action, 'PUT', connectionPath(http, connectionId, '/models/voice'), body),
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(
    http: ScopedHttp,
    action: CatalogSettingsAction,
    method: string,
    path: string,
    body?: unknown,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action)
    }
}

function safely(error: unknown, action: CatalogSettingsAction): unknown {
    if (!(error instanceof Error)) return error
    if (error instanceof TypeError) return new ApiError(0, networkFailure)
    const status = error instanceof ApiError ? error.status : 0
    if (status === 403 && isGenericRefusal(403, error.message)) {
        return new ApiError(403, forbiddenMessage(action))
    }
    if (status === 404 && isGenericRefusal(404, error.message)) {
        return new ApiError(404, notFoundMessage(action))
    }
    return error
}

function isGenericRefusal(status: number, message: string): boolean {
    const trimmed = message.trim()
    return (
        !trimmed ||
        trimmed === 'Forbidden' ||
        trimmed === 'Not Found' ||
        trimmed === `The server refused the request (${status}).`
    )
}

function forbiddenMessage(action: CatalogSettingsAction): string {
    if (action === 'spaceModels') return 'You cannot view models in this space.'
    if (action === 'setModelFavorite') return 'You cannot change model favorites in this space.'
    return 'Only owners and admins of this space can change model settings.'
}

function notFoundMessage(action: CatalogSettingsAction): string {
    if (action === 'spaceModels') return 'That space is no longer available.'
    if (action === 'setModelFavorite') return 'That model connection or space is no longer available.'
    return 'That model, connection, or space is no longer available.'
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}

function connectionPath(http: ScopedHttp, connectionId: string, rest: string): string {
    return spacePath(http, `/model-connections/${encodeURIComponent(connectionId)}${rest}`)
}
