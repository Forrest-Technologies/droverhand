import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    messageIdOf,
    readRemoved,
    readRetriedRun,
    readStartedRun,
    readRewrittenMessage,
    readTurnMessage,
    runIdOf,
    textOf,
    threadIdOf,
    wasOf,
} from './turnActions.ts'

export const turnActions = [
    'rewrite',
    'resend',
    'regenerate',
    'removeTurn',
    'undoTurn',
    'showVersion',
    'retryRun',
    'steerQueued',
] as const

export async function handleTurnActions(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
    userId = '',
) {
    const marks = Array.isArray(args.references) ? { references: args.references } : {}
    if (action === 'rewrite') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        const body: { text: string; was?: string } = { text: textOf(args), ...marks }
        const was = wasOf(args)
        if (was !== undefined) body.was = was
        return readRewrittenMessage(
            await call(http, 'PUT', messagePath(http, threadId, messageId), body),
            userId,
        )
    }
    if (action === 'resend') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        return readStartedRun(
            await call(http, 'POST', messagePath(http, threadId, messageId, '/edit'), { text: textOf(args), ...marks }),
        )
    }
    if (action === 'regenerate') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        return readStartedRun(await call(http, 'POST', messagePath(http, threadId, messageId, '/regenerate')))
    }
    if (action === 'removeTurn') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        return readRemoved(await call(http, 'DELETE', messagePath(http, threadId, messageId)))
    }
    if (action === 'undoTurn') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        await call(http, 'POST', messagePath(http, threadId, messageId, '/restore'))
        return undefined
    }
    if (action === 'showVersion') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        await call(http, 'POST', messagePath(http, threadId, messageId, '/show'))
        return undefined
    }
    if (action === 'retryRun') {
        return readRetriedRun(
            await call(http, 'POST', spacePath(http, `/runs/${encodeURIComponent(runIdOf(args))}/retry`)),
        )
    }
    if (action === 'steerQueued') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        const runId = runIdOf(args)
        return readTurnMessage(
            await call(
                http,
                'POST',
                `${messagePath(http, threadId, messageId, '/steer')}?runId=${encodeURIComponent(runId)}`,
            ),
            userId,
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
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

function messagePath(http: ScopedHttp, threadId: string, messageId: string, rest = ''): string {
    return spacePath(
        http,
        `/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}${rest}`,
    )
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
