import { apiUrl, parseOrigin } from '../origin.ts'
import { callCapabilitiesPath } from './frames.ts'
import type { CallScope, ProbeFetch, ProbeResponse } from './ports.ts'
import { callAuthHeaders } from './probe.ts'

export const callCapabilitiesTimeoutMs = 5_000

export type CallCapabilitiesOutcome =
    | { kind: 'ready'; videoAvailable: boolean }
    | { kind: 'aborted' }
    | { kind: 'stale' }

/**
 * Asks whether this conversation may show a live face.
 * Only HTTP 200 with JSON `{ videoAvailable: true }` grants video.
 * Any other answer leaves `videoAvailable` false so the call can stay on audio.
 * This does not use the shared HTTP helper: a missing route is not a failed call.
 */
export async function readCallVideoAvailable(
    scope: CallScope,
    fetchImpl: ProbeFetch,
    options: { signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<CallCapabilitiesOutcome> {
    const origin = parseOrigin(scope.origin)
    const bearer = await Promise.resolve(scope.bearer())
    if (options.signal?.aborted) return { kind: 'aborted' }
    if (!scope.current()) return { kind: 'stale' }
    const timeoutMs = options.timeoutMs ?? callCapabilitiesTimeoutMs
    const gate = link(options.signal, timeoutMs)
    let response: ProbeResponse
    try {
        response = await fetchImpl(apiUrl(origin, callCapabilitiesPath(scope.spaceId, scope.threadId)), {
            method: 'GET',
            headers: callAuthHeaders(scope, bearer),
            redirect: 'manual',
            credentials: scope.mode === 'browser' ? 'include' : 'omit',
            signal: gate.signal,
        })
    } catch {
        gate.clear()
        if (options.signal?.aborted) return { kind: 'aborted' }
        if (!scope.current()) return { kind: 'stale' }
        return { kind: 'ready', videoAvailable: false }
    }
    try {
        if (options.signal?.aborted) {
            await drain(response)
            return { kind: 'aborted' }
        }
        if (!scope.current()) {
            await drain(response)
            return { kind: 'stale' }
        }
        if (response.status !== 200) {
            await drain(response)
            return { kind: 'ready', videoAvailable: false }
        }
        return { kind: 'ready', videoAvailable: await literalVideoAvailable(response) }
    } finally {
        gate.clear()
    }
}

/** True only when the body is a JSON object whose `videoAvailable` is the boolean `true`. */
export function videoAvailableFromBody(value: unknown): boolean {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return false
    return (value as { videoAvailable?: unknown }).videoAvailable === true
}

async function literalVideoAvailable(response: ProbeResponse): Promise<boolean> {
    let text = ''
    try {
        text = await response.text()
    } catch {
        return false
    }
    if (!text) return false
    try {
        return videoAvailableFromBody(JSON.parse(text) as unknown)
    } catch {
        return false
    }
}

async function drain(response: ProbeResponse) {
    await response.text().catch(() => {})
}

function link(
    caller: AbortSignal | undefined,
    timeoutMs: number,
): { signal: AbortSignal; clear: () => void } {
    const linked = new AbortController()
    const timer = setTimeout(() => {
        const error = new Error('The request ran out of time.')
        error.name = 'AbortError'
        linked.abort(error)
    }, timeoutMs)
    const onCaller = () => linked.abort(caller?.reason)
    if (caller?.aborted) linked.abort(caller.reason)
    else caller?.addEventListener('abort', onCaller)
    return {
        signal: linked.signal,
        clear() {
            clearTimeout(timer)
            caller?.removeEventListener('abort', onCaller)
        },
    }
}
