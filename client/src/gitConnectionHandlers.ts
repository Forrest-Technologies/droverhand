// Contract v1 Git connection actions. Each action sends one request with no automatic retries
// and no automatic browser launches. A personal access token passes through into one request body;
// nothing in this module persists it, logs it, returns it, or repeats it in an error.

import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    connectGitAccountBodyOf,
    gitAccountIdOf,
    gitAttemptIdOf,
    gitBotIdOf,
    gitHostOf,
    gitTokenCheckOf,
    readBotGitAccessList,
    readGitAccount,
    readGitOverview,
    readGitRepositories,
    readGitSignInProgress,
    readGitSignInStarted,
    readGitTokenChecked,
    setGitAccessBodyOf,
} from './gitConnections.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const gitConnectionActions = [
    'gitOverview',
    'startGitSignIn',
    'checkGitSignIn',
    'checkGitToken',
    'connectGitAccount',
    'disconnectGitAccount',
    'setGitAccess',
    'gitRepositories',
    'botGitAccess',
] as const

export type GitConnectionAction = (typeof gitConnectionActions)[number]

/**
 * Every Git write, sign-in attempt, token check, and account-bound repository lookup stays bound
 * to the active space so a stale view left open in another space never switches workspaces back.
 */
export const gitConnectionSpaceBound = gitConnectionActions.filter(
    (name) => name !== 'gitOverview' && name !== 'botGitAccess',
)

export async function handleGitConnections(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
) {
    if (action === 'gitOverview') {
        return readGitOverview(await call(http, action, 'GET', gitPath(http, '')))
    }
    if (action === 'startGitSignIn') {
        const body = { host: gitHostOf(args) }
        return readGitSignInStarted(await call(http, action, 'POST', gitPath(http, '/sign-in'), body))
    }
    if (action === 'checkGitSignIn') {
        const attemptId = gitAttemptIdOf(args)
        return readGitSignInProgress(
            await call(http, action, 'GET', gitPath(http, `/sign-in/${encodeURIComponent(attemptId)}`)),
        )
    }
    if (action === 'checkGitToken') {
        const { body, secrets } = gitTokenCheckOf(args)
        return readGitTokenChecked(await call(http, action, 'POST', gitPath(http, '/token'), body, secrets))
    }
    if (action === 'connectGitAccount') {
        const body = connectGitAccountBodyOf(args)
        return readGitAccount(await call(http, action, 'POST', gitPath(http, '/accounts'), body))
    }
    if (action === 'disconnectGitAccount') {
        await call(http, action, 'DELETE', accountPath(http, args))
        return undefined
    }
    if (action === 'setGitAccess') {
        const path = `${accountPath(http, args)}/access`
        const body = setGitAccessBodyOf(args)
        return readGitAccount(await call(http, action, 'PUT', path, body))
    }
    if (action === 'gitRepositories') {
        return readGitRepositories(await call(http, action, 'GET', `${accountPath(http, args)}/repositories`))
    }
    if (action === 'botGitAccess') {
        const botId = gitBotIdOf(args)
        return readBotGitAccessList(
            await call(http, action, 'GET', spacePath(http, `/bots/${encodeURIComponent(botId)}/git`)),
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(
    http: ScopedHttp,
    action: string,
    method: string,
    path: string,
    body?: unknown,
    secrets: readonly string[] = [],
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action, secrets)
    }
}

function safely(error: unknown, action: string, secrets: readonly string[]): unknown {
    if (!(error instanceof Error)) return error
    const status = error instanceof ApiError ? error.status : 0
    // A server, proxy, or host fetch that repeats the request body must not put a token on a screen.
    if (reflectsSecret(error, secrets)) {
        return new ApiError(status, 'The server refused the request.')
    }
    if (error instanceof TypeError) return new ApiError(0, error.message)
    if (status === 403 && isGenericRefusal(403, error.message)) {
        return new ApiError(
            403,
            action === 'botGitAccess'
                ? 'You cannot read this bot’s Git access.'
                : 'Only owners and admins of this space can manage Git connections.',
        )
    }
    if (status === 404 && isGenericRefusal(404, error.message)) {
        return new ApiError(404, notFoundMessage(action))
    }
    return error
}

function reflectsSecret(error: Error, secrets: readonly string[]): boolean {
    if (secrets.length === 0) return false
    const fragments: string[] = [error.message]
    if (error instanceof ApiError) {
        if (error.refusal) fragments.push(error.refusal)
        if (error.conflict !== undefined) {
            try {
                fragments.push(JSON.stringify(error.conflict))
            } catch {
                fragments.push(String(error.conflict))
            }
        }
    }
    const combined = fragments.join('\n')
    for (const secret of secrets) {
        if (!secret) continue
        if (combined.includes(secret)) return true
        const encoded = encodeURIComponent(secret)
        if (encoded !== secret && combined.includes(encoded)) return true
    }
    return false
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

function notFoundMessage(action: string): string {
    if (action === 'checkGitSignIn') {
        return 'That Git sign-in ended or is no longer available. Start again.'
    }
    if (action === 'botGitAccess') {
        return 'That bot or space is no longer available.'
    }
    if (action === 'disconnectGitAccount' || action === 'setGitAccess' || action === 'gitRepositories') {
        return 'That Git account or space is no longer available.'
    }
    return 'That space is no longer available.'
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}

function gitPath(http: ScopedHttp, rest: string): string {
    return spacePath(http, `/git${rest}`)
}

function accountPath(http: ScopedHttp, args: Record<string, unknown>): string {
    return gitPath(http, `/accounts/${encodeURIComponent(gitAccountIdOf(args))}`)
}
