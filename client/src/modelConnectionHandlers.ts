// A key passes through here into one request body. Nothing in this module keeps it, returns it,
// or repeats it in an error.

import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { connectionIdOf } from './botEditor.ts'
import {
    ModelConnectionProblem,
    readConnectionTest,
    readModelConnection,
    readProviderKinds,
} from './modelConnections.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const modelConnectionActions = [
    'modelProviderKinds',
    'createModelConnection',
    'testModelConnection',
    'rekeyModelConnection',
    'removeModelConnection',
] as const

/** The actions that change a connection. Only owners and admins of the space may use them. */
export const modelConnectionWrites = modelConnectionActions.filter((name) => name !== 'modelProviderKinds')

export async function handleModelConnections(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'modelProviderKinds') {
        return readProviderKinds(await call(http, 'GET', '/api/model-provider-kinds'))
    }
    if (action === 'createModelConnection') {
        const body = {
            name: required(args.name, 'Give the connection a name.'),
            kind: required(args.kind, 'Choose a provider.'),
            baseUrl: given(args.baseUrl),
            apiKey: given(args.apiKey),
            defaultModel: given(args.defaultModel),
        }
        return readModelConnection(await call(http, 'POST', connectionsPath(http), body, body.apiKey))
    }
    if (action === 'testModelConnection') {
        return readConnectionTest(await call(http, 'POST', `${connectionPath(http, args)}/test`))
    }
    if (action === 'rekeyModelConnection') {
        const path = `${connectionPath(http, args)}/key`
        const apiKey = required(args.apiKey, 'Paste a key.')
        return readModelConnection(await call(http, 'PUT', path, { apiKey }, apiKey))
    }
    if (action === 'removeModelConnection') {
        await call(http, 'DELETE', connectionPath(http, args))
        return undefined
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function given(value: unknown): string | null {
    return typeof value === 'string' && value.trim() ? value : null
}

function required(value: unknown, missing: string): string {
    const found = given(value)
    if (found === null) throw new ModelConnectionProblem(missing)
    return found
}

async function call(
    http: ScopedHttp,
    method: string,
    path: string,
    body?: unknown,
    secret: string | null = null,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, method, secret)
    }
}

function safely(error: unknown, method: string, secret: string | null): unknown {
    if (!(error instanceof Error)) return error
    const status = error instanceof ApiError ? error.status : 0
    // A server or a proxy that repeats the request body must not put the key on a screen.
    if (secret && error.message.includes(secret.trim())) return new ApiError(status, 'The server refused the request.')
    if (status === 403) return new ApiError(status, 'Only owners and admins of this space can change model connections.')
    if (status === 404 && method !== 'GET') return new ApiError(status, 'That model connection or space is no longer available.')
    if (status === 503 && secret) return new ApiError(status, 'The server cannot store keys right now.')
    return error
}

function connectionsPath(http: ScopedHttp): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/model-connections`
}

function connectionPath(http: ScopedHttp, args: Record<string, unknown>): string {
    return `${connectionsPath(http)}/${encodeURIComponent(connectionIdOf(args))}`
}
