import type { Connection, Request } from './client.ts'

export type ProviderKind = {
    kind: string
    displayName: string
    keyRule: 'required' | 'optional' | 'none'
    addressRule: 'required' | 'fixed'
    keyHint: string | null
    addressHint: string | null
}

export type TestResult = {
    succeeded: boolean
    failure: string | null
    message: string
    connection: Connection
}

export function keyProviders(kinds: ProviderKind[]) {
    return kinds.filter((item) => !item.kind.endsWith('_signin'))
}

type Draft =
    | { connection: Connection; apiKey: string }
    | { provider: ProviderKind; name: string; baseUrl: string; defaultModel: string; apiKey: string }

export function connectionWrite(fields: Draft) {
    const apiKey = fields.apiKey.trim()
    if ('connection' in fields) {
        if (!apiKey) return { problem: 'Enter a new API key.' }
        return { action: 'rekeyModelConnection', args: { connection: fields.connection.id, apiKey } }
    }
    const { provider } = fields
    const name = fields.name.trim()
    const defaultModel = fields.defaultModel.trim()
    const baseUrl = fields.baseUrl.trim()
    if (!name) return { problem: 'Enter a connection name.' }
    if (provider.addressRule === 'required') {
        try {
            const url = new URL(baseUrl)
            if (
                !/^https?:\/\//i.test(baseUrl) ||
                !url.hostname ||
                url.username ||
                url.password ||
                /[?#]/.test(baseUrl)
            ) {
                return { problem: 'Use an HTTP or HTTPS address without credentials, a query or a fragment.' }
            }
        } catch {
            return { problem: 'Enter the full server address starting with http:// or https://.' }
        }
    }
    if (provider.keyRule === 'required' && !apiKey) return { problem: 'Enter an API key.' }
    return {
        action: 'createModelConnection',
        args: {
            name,
            kind: provider.kind,
            ...(provider.addressRule === 'required' && { baseUrl }),
            ...(provider.keyRule !== 'none' && apiKey && { apiKey }),
            ...(defaultModel && { defaultModel }),
        },
    }
}

export async function testConnection(request: Request, saved: Connection): Promise<TestResult> {
    try {
        return await request<TestResult>('testModelConnection', { connection: saved.id })
    } catch {
        // The connection already exists. Recovery must not repeat a create or key change.
        return {
            succeeded: false,
            message: 'Couldn’t test the saved connection. Check your network and test again.',
            failure: null,
            connection: saved,
        }
    }
}

export function removalProblem(error: unknown) {
    if (error && typeof error === 'object' && 'status' in error && error.status === 409) {
        return 'This connection is in use. Change any bots or space defaults that use it and disconnect saved sign-ins before removing it.'
    }
    return 'Couldn’t confirm removal. Reload the connections before trying again.'
}
