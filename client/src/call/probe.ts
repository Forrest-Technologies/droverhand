import { apiUrl, parseOrigin } from '../origin.ts'
import { callPath } from './frames.ts'
import type { CallScope, ProbeFetch, ProbeResponse } from './ports.ts'

export type ProbeOutcome =
    | { kind: 'status'; status: number; title: string | null }
    | { kind: 'failed'; problem: string }
    | { kind: 'aborted' }
    | { kind: 'stale' }

const redirected = 'The server redirected the request.'
const unreachable = 'Couldn’t connect. Try again.'

/**
 * Asks whether this space and thread would accept a call.
 * 426 is the only status that continues. The body of a refusal is the sentence to show.
 * This does not use the shared HTTP helper: that helper treats every non-2xx response as a failure,
 * and 426 is the successful probe.
 */
export async function probeCall(scope: CallScope, fetchImpl: ProbeFetch, signal?: AbortSignal): Promise<ProbeOutcome> {
    const origin = parseOrigin(scope.origin)
    const bearer = await Promise.resolve(scope.bearer())
    if (!scope.current()) return { kind: 'stale' }
    let response: ProbeResponse
    try {
        response = await fetchImpl(apiUrl(origin, callPath(scope.spaceId, scope.threadId)), {
            method: 'GET',
            headers: callAuthHeaders(scope, bearer),
            redirect: 'manual',
            credentials: scope.mode === 'browser' ? 'include' : 'omit',
            signal,
        })
    } catch (error) {
        if (isAbort(error)) return { kind: 'aborted' }
        return { kind: 'failed', problem: unreachable }
    }
    if (response.status === 0 || (response.status >= 300 && response.status < 400)) {
        await drain(response)
        return { kind: 'failed', problem: redirected }
    }
    if (response.status === 426) {
        await drain(response)
        return { kind: 'status', status: 426, title: null }
    }
    return { kind: 'status', status: response.status, title: await problemTitle(response) }
}

export function callSocketUrl(origin: string, spaceId: string, threadId: string, query: string): string {
    const httpUrl = new URL(apiUrl(parseOrigin(origin), callPath(spaceId, threadId)))
    const socketOrigin = httpUrl.origin.replace(/^http/, 'ws')
    return new URL(`${httpUrl.pathname}?${query}`, socketOrigin).href
}

export type ScopedSession = {
    origin: string | null
    spaceId: string | null
    generation: number
    person: { userId: string; email: string } | null
}

export type CapturedScope = {
    origin: string
    spaceId: string
    threadId: string
    accountId: string
    generation: number
}

/** True while the signed-in session is still the one captured when the call started. */
export function sameCallScope(session: ScopedSession, captured: CapturedScope, threadId: string): boolean {
    if (!session.person || !session.origin || !session.spaceId) return false
    if (session.origin !== captured.origin || session.spaceId !== captured.spaceId) return false
    if (session.generation !== captured.generation || threadId !== captured.threadId) return false
    return session.person.userId === captured.accountId || session.person.email === captured.accountId
}

/** Bearer or device cookie for a call GET. Never puts a token on the URL. */
export function callAuthHeaders(scope: CallScope, bearer: string | null): Headers {
    const headers = new Headers()
    headers.set('Accept', 'application/problem+json, application/json')
    if (bearer) {
        headers.set('Authorization', `Bearer ${bearer}`)
        return headers
    }
    if (scope.mode === 'device') {
        const cookie = scope.cookie()
        if (cookie) headers.set('Cookie', cookie)
    }
    return headers
}

async function problemTitle(response: ProbeResponse): Promise<string> {
    const fallback = `The server refused the request (${response.status}).`
    let text = ''
    try {
        text = await response.text()
    } catch {
        return fallback
    }
    if (!text) return fallback
    try {
        const value = JSON.parse(text) as unknown
        if (!value || typeof value !== 'object' || Array.isArray(value)) return fallback
        const title = (value as { title?: unknown }).title
        return typeof title === 'string' && title ? title : fallback
    } catch {
        return fallback
    }
}

async function drain(response: ProbeResponse) {
    await response.text().catch(() => {})
}

function isAbort(error: unknown): boolean {
    return error instanceof Error && error.name === 'AbortError'
}
