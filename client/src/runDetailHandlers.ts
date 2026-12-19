import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    activityQuery,
    callIdOf,
    decisionOf,
    readActivity,
    readRunPage,
    readRunSummary,
    readRunUsage,
    readWaitingPage,
    runIdOf,
    runsQuery,
    threadIdOf,
    waitingQuery,
} from './runDetail.ts'

export const runDetailActions = ['waiting', 'answer', 'activity', 'run', 'runs', 'usage'] as const

export async function handleRunDetail(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'waiting') {
        return readWaitingPage(await call(http, 'GET', spacePath(http, `/runs/waiting${waitingQuery(args)}`)))
    }
    if (action === 'runs') {
        return readRunPage(await call(http, 'GET', spacePath(http, `/runs${runsQuery(args)}`)))
    }
    if (action === 'run') {
        return readRunSummary(await call(http, 'GET', spacePath(http, `/runs/${encodeURIComponent(runIdOf(args))}`)))
    }
    if (action === 'usage') {
        return readRunUsage(await call(http, 'GET', spacePath(http, `/runs/${encodeURIComponent(runIdOf(args))}/usage`)))
    }
    if (action === 'activity') {
        const threadId = threadIdOf(args)
        const root = typeof args.run === 'string' && args.run ? runIdOf(args) : undefined
        const events = await call(
            http,
            'GET',
            spacePath(http, `/threads/${encodeURIComponent(threadId)}/tool-events${activityQuery(args)}`),
        )
        return readActivity(events, root)
    }
    if (action === 'answer') {
        const callId = callIdOf(args)
        const decision = decisionOf(args)
        return readRunSummary(
            await call(http, 'POST', spacePath(http, `/tool-calls/${encodeURIComponent(callId)}/decision`), decision),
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

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
