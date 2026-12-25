import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    botIdOf,
    createProjectIdOf,
    createTitleOf,
    messageIdOf,
    moveProjectIdOf,
    readSidePage,
    readThread,
    sideBeforeOf,
    threadIdOf,
} from './thread.ts'

export const threadActions = ['thread', 'startChat', 'yourChats', 'create', 'sideChats', 'deleteSide', 'fork', 'move'] as const

export async function handleThread(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'thread') {
        const threadId = threadIdOf(args)
        return readThread(await call(http, 'GET', threadPath(http, threadId)))
    }
    if (action === 'startChat')
        return readThread(await call(http, 'POST', `/api/spaces/${encodeURIComponent(http.spaceId)}/chats`))
    if (action === 'create') {
        const botId = botIdOf(args)
        return readThread(
            await call(http, 'POST', `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}/threads`, {
                title: createTitleOf(args),
                projectId: createProjectIdOf(args),
            }),
        )
    }
    if (action === 'sideChats' || action === 'yourChats') {
        const page = action === 'yourChats' ? 'chats' : `bots/${encodeURIComponent(botIdOf(args))}/side-chats`
        const before = sideBeforeOf(args)
        const query = before
            ? `?beforeActivityAt=${encodeURIComponent(before.lastActivityAt)}&beforeId=${encodeURIComponent(before.id)}`
            : ''
        return readSidePage(
            await call(http, 'GET', `/api/spaces/${encodeURIComponent(http.spaceId)}/${page}${query}`),
        )
    }
    if (action === 'deleteSide') {
        const query = args.onlyIfEmpty === true ? '?onlyIfEmpty=true' : ''
        await call(http, 'DELETE', threadPath(http, threadIdOf(args)) + query)
        return undefined
    }
    if (action === 'fork') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        return readThread(
            await call(http, 'POST', `${threadPath(http, threadId)}/messages/${encodeURIComponent(messageId)}/fork`),
        )
    }
    if (action === 'move') {
        const threadId = threadIdOf(args)
        return readThread(
            await call(http, 'PUT', `${threadPath(http, threadId)}/project`, { projectId: moveProjectIdOf(args) }),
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

function threadPath(http: ScopedHttp, threadId: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/threads/${encodeURIComponent(threadId)}`
}
