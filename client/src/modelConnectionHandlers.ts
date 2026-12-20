// A key passes through here into one request body. Nothing in this module keeps it, returns it,
// or repeats it in an error.

import { readProviderOptions, type SignInStart } from './providerOptions.ts'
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
    'modelProviderOptions',
    'startModelSignIn',
    'readModelSignIn',
    'finishModelSignIn',
    'cancelModelSignIn',
    'signOutModel',
    'createModelConnection',
    'testModelConnection',
    'rekeyModelConnection',
    'removeModelConnection',
] as const

/** Keep connection changes and personal sign-in attempts bound to the active space. */
export const modelConnectionWrites = modelConnectionActions.filter((name) => name !== 'modelProviderKinds')

export async function handleModelConnections(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'modelProviderOptions') {
        return readProviderOptions(await call(http, 'GET', '/api/model-provider-kinds'))
    }
    if (action.endsWith('ModelSignIn') || action === 'signOutModel') {
        return signIn(http, action, args)
    }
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

async function signIn(http: ScopedHttp, action: string, args: Record<string, unknown>) {
    const root = connectionsPath(http) + '/sign-in'
    const invalid = new ModelConnectionProblem('Couldn’t read the sign-in response.')
    async function send(method: string, path: string, body?: unknown) {
        try {
            const result = await http.request(method, path, body)
            if (result.status < 200 || result.status >= 300) throw new ApiError(result.status, '')
            return result.value
        } catch (error) {
            const status = error instanceof ApiError ? error.status : 0
            throw new ApiError(status, status === 403 ? 'This server does not allow that sign-in.'
                : status === 404 ? 'This sign-in is no longer available.'
                : 'Couldn’t confirm sign-in status. Check your connections before trying again.')
        }
    }
    if (action === 'signOutModel') {
        await send('DELETE', connectionPath(http, args) + '/sign-in')
        return
    }
    if (action === 'startModelSignIn') {
        const kind = required(args.kind, 'Choose a sign-in provider.')
        if (!kind.endsWith('_signin')) throw new ModelConnectionProblem('Choose a sign-in provider.')
        // Poe needs a loopback return. Device flows use the provider code instead.
        const redirectUri = kind === 'poe_signin' ? 'http://localhost:53694/auth/callback' : null
        const result = await send('POST', root, { kind, redirectUri }) as SignInStart
        if (!result || typeof result.address !== 'string' || !['paste', 'poll', 'return'].includes(result.wait)) throw invalid
        try {
            const url = new URL(result.address)
            if (url.protocol !== 'https:' || url.username || url.password) throw invalid
        } catch {
            throw invalid
        }
        const attemptId = connectionIdOf({ connection: result.attemptId })
        return { attemptId, address: result.address, wait: result.wait,
            code: typeof result.code === 'string' ? result.code : undefined }
    }
    const path = root + '/' + connectionIdOf({ connection: args.attemptId })
    if (action === 'cancelModelSignIn') {
        await send('DELETE', path)
        return
    }
    if (action === 'finishModelSignIn') {
        let query = required(args.query, 'Paste the return address or code.').trim()
        if (/^https?:\/\//i.test(query)) {
            try {
                query = new URL(query).search.slice(1)
            } catch {
                throw invalid
            }
        }
        if (!query || query.length > 16384) throw new ModelConnectionProblem('Check the return address or code.')
        return readModelConnection(await send('POST', path + '/finish', { query }))
    }
    const result = await send('GET', path) as { status: string; connection: unknown }
    if (!result || !['waiting', 'done', 'expired', 'refused'].includes(result.status)) throw invalid
    return { status: result.status, connection: result.status === 'done' ? readModelConnection(result.connection) : null }
}
