// Shared TypeScript transport for system.status:
// GetStatus (policyStatus -> GET /api/status) and
// GetSpaceStatus (spaceStatus -> GET /api/spaces/{spaceId}/status).
//
// Each action sends one GET request on the signed-in server with no automatic retries.
// policyStatus is account-scoped and never switches the active space; spaceStatus is
// bound to the active space and lets the server authorize owner/admin access.

import { ApiError } from './http.ts'
import {
    readPolicyStatus,
    readStatusReport,
    spaceIdOf,
    type PolicyStatus,
    type StatusReport,
} from './systemStatus.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const systemStatusActions = ['policyStatus', 'spaceStatus'] as const

export type SystemStatusAction = (typeof systemStatusActions)[number]

/** Space-bound status actions. Stale views from another space must not switch the active workspace. */
export const systemStatusSpaceBound = ['spaceStatus'] as const

export type StatusHttp = {
    spaceId: string | null
    request(method: string, path: string, body?: unknown): Promise<{ status: number; value: unknown }>
}

const networkFailure = 'Couldn’t connect. Try again.'

export async function handleSystemStatus(
    http: StatusHttp,
    action: string,
): Promise<PolicyStatus | StatusReport> {
    if (action === 'policyStatus') {
        return readPolicyStatus(await call(http, action, '/api/status'))
    }
    if (action === 'spaceStatus') {
        const spaceId = spaceIdOf(http.spaceId)
        return readStatusReport(
            await call(http, action, `/api/spaces/${encodeURIComponent(spaceId)}/status`),
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: StatusHttp, action: SystemStatusAction, path: string): Promise<unknown> {
    try {
        const result = await http.request('GET', path)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action)
    }
}

function safely(error: unknown, action: SystemStatusAction): unknown {
    if (!(error instanceof Error)) return error
    if (error instanceof TypeError) return new ApiError(0, networkFailure)
    const status = error instanceof ApiError ? error.status : 0
    if (status === 401 && isGenericRefusal(401, error.message)) {
        return new ApiError(401, 'Sign in before continuing.')
    }
    if (status === 403 && isGenericRefusal(403, error.message)) {
        return new ApiError(403, forbiddenMessage(action))
    }
    if (status === 404 && isGenericRefusal(404, error.message)) {
        return new ApiError(404, notFoundMessage(action))
    }
    if (status === 503 && isGenericRefusal(503, error.message)) {
        return new ApiError(503, 'Server status is temporarily unavailable.')
    }
    return error
}

function isGenericRefusal(status: number, message: string): boolean {
    const trimmed = message.trim()
    return (
        !trimmed ||
        trimmed === 'Unauthorized' ||
        trimmed === 'Forbidden' ||
        trimmed === 'Not Found' ||
        trimmed === 'Service Unavailable' ||
        trimmed === `The server refused the request (${status}).`
    )
}

function forbiddenMessage(action: SystemStatusAction): string {
    if (action === 'spaceStatus') return 'Only space owners and admins can view status.'
    return 'You cannot view this server’s policy status.'
}

function notFoundMessage(action: SystemStatusAction): string {
    if (action === 'spaceStatus') return 'That space is not available.'
    return 'Server policy status is not available.'
}
