// Shared TypeScript transport for what a bot changed or wants to change overnight.
//
// Each action sends one request with no automatic retries. The server's own sentence is kept when it
// refuses, because it says what was edited or how to make room.

import { isUuid } from './attachmentBounds.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf } from './botRoutines.ts'
import { readDream, readDreams } from './dreams.ts'
import { ApiError } from './http.ts'

export const dreamActions = ['dreams', 'answerDream', 'undoDream'] as const

const failed: Record<string, string> = {
    dreams: 'Couldn’t check for overnight changes. Try again.',
    answerDream: 'Couldn’t confirm the answer. Try again.',
    undoDream: 'Couldn’t confirm the undo. Try again.',
}

export async function handleDreams(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    switch (action) {
        case 'dreams':
            return readDreams(await call(http, action, 'GET', `bots/${botIdOf(args)}/dreams`))
        case 'answerDream':
            if (typeof args.approved !== 'boolean') throw new Error('Choose whether to apply the changes.')
            return readDream(await call(http, action, 'POST', `dreams/${idOf(args.dream)}/decision`, { approved: args.approved }))
        case 'undoDream':
            return readDream(await call(http, action, 'POST', `dreams/${idOf(args.dream)}/undo`))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function idOf(value: unknown) {
    if (typeof value !== 'string' || !isUuid(value)) throw new Error('These changes are no longer available.')
    return value
}

async function call(http: ScopedHttp, action: string, method: string, path: string, body?: object) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, `/api/spaces/${encodeURIComponent(http.spaceId)}/${path}`, body)
        if (result.status >= 200 && result.status < 300) return result.value
        throw new ApiError(result.status, `The server refused the request (${result.status}).`)
    } catch (error) {
        const status = error instanceof ApiError ? error.status : 0
        if (status === 401) throw new ApiError(401, 'Sign in before continuing.')
        if (status === 404) throw new ApiError(404, 'These changes are no longer available.')
        throw status >= 400 && status < 500 ? error : new ApiError(status, failed[action])
    }
}
