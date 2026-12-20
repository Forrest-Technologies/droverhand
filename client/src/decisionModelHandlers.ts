// A key passes through here into one request body. Nothing in this module keeps it, returns it,
// or repeats it in an error.

import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    DecisionModelProblem,
    priceOf,
    readDecisionModel,
    readDecisionModelState,
    readDecisionModelTest,
    readFastComputerUse,
} from './decisionModel.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const decisionModelActions = [
    'decisionModel',
    'setDecisionModel',
    'testDecisionModel',
    'rekeyDecisionModel',
    'removeDecisionModel',
    'setFastComputerUse',
] as const

/** The actions that change or test the model. Only owners and admins of the space may use them. */
export const decisionModelWrites = decisionModelActions.filter((name) => name !== 'decisionModel')

export async function handleDecisionModel(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'decisionModel') {
        return readDecisionModelState(await call(http, action, 'GET', ''))
    }
    if (action === 'setDecisionModel') {
        const body = {
            kind: required(args.kind, 'Choose a provider.'),
            model: required(args.model, 'Name the model.'),
            address: given(args.address),
            // `args.account` names the signed-in person, so the provider's account id has its own name.
            account: given(args.accountId),
            apiKey: given(args.apiKey),
            inputPricePerMillion: priceOf(args.inputPricePerMillion),
        }
        return readDecisionModel(await call(http, action, 'PUT', '', body, body.apiKey))
    }
    if (action === 'testDecisionModel') {
        return readDecisionModelTest(await call(http, action, 'POST', '/test'))
    }
    if (action === 'rekeyDecisionModel') {
        const apiKey = required(args.apiKey, 'Paste a key.')
        return readDecisionModel(await call(http, action, 'PUT', '/key', { apiKey }, apiKey))
    }
    if (action === 'removeDecisionModel') {
        await call(http, action, 'DELETE', '')
        return undefined
    }
    if (action === 'setFastComputerUse') {
        const enabled = args.enabled
        if (typeof enabled !== 'boolean') throw new DecisionModelProblem('Choose whether fast computer use is on.')
        return readFastComputerUse(await call(http, action, 'PUT', '/fast-computer-use', { enabled }))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function given(value: unknown): string | null {
    return typeof value === 'string' && value.trim() ? value : null
}

function required(value: unknown, missing: string): string {
    const found = given(value)
    if (found === null) throw new DecisionModelProblem(missing)
    return found
}

async function call(
    http: ScopedHttp,
    action: string,
    method: string,
    rest: string,
    body?: unknown,
    secret: string | null = null,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/decision-model${rest}`
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action, secret)
    }
}

function safely(error: unknown, action: string, secret: string | null): unknown {
    if (!(error instanceof Error)) return error
    const status = error instanceof ApiError ? error.status : 0
    // A server or a proxy that repeats the request body must not put the key on a screen.
    if (secret && error.message.includes(secret.trim())) return new ApiError(status, 'The server refused the request.')
    if (status === 403) return new ApiError(status, 'Only owners and admins of this space can change the decision model.')
    // A test answers 404 when the connection changed while the provider was being asked, too.
    if (status === 404 && action === 'testDecisionModel') {
        return new ApiError(status, 'The decision model could not be tested. Reload it and try again.')
    }
    if (status === 404 && action !== 'decisionModel') {
        return new ApiError(status, 'That decision model or space is no longer available.')
    }
    if (status === 503 && (secret || action === 'testDecisionModel')) {
        return new ApiError(status, 'The server cannot use stored keys right now.')
    }
    return error
}
