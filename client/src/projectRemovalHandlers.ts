// Shared TypeScript transport for projects.removal:
// DownloadProjectFile, RemoveProjectFile, and RemoveProject.
//
// Downloads read the server's /files/rules cap (bounded by a hard client limit),
// stream bounded bytes over the session-bound attachment gateway, and deliver the
// file through the existing HostFileOperations.save port without returning raw
// bytes to UI state. Destructive removals require explicit confirmation and never
// retry automatically.

import {
    AttachmentScopeChanged,
    isUuid,
    oversizeProblem,
    sameScope,
    type AttachmentScope,
} from './attachmentBounds.ts'
import type { AttachmentFetchResponse, AttachmentGateway } from './attachmentHandlers.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import { ApiError, isAbort } from './http.ts'
import { apiUrl, parseOrigin } from './origin.ts'
import { ProjectProblem } from './projects.ts'
import {
    contentLengthOf,
    dispositionOf,
    downloadProjectFileInputOf,
    mediaTypeOf,
    projectProblemMaxBytes,
    projectRulesMaxBytes,
    readFileRulesBytes,
    removeProjectFileInputOf,
    removeProjectInputOf,
    resolveSavedFileName,
    type ProjectFileDownloadReceipt,
    type RemovedProject,
    type RemovedProjectFile,
} from './projectRemoval.ts'
import { decodeUtf8 } from './speech.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const projectRemovalActions = [
    'downloadProjectFile',
    'removeProjectFile',
    'removeProject',
] as const

export type ProjectRemovalAction = (typeof projectRemovalActions)[number]

const emptyId = '00000000-0000-0000-0000-000000000000'
const sessionChanged = 'The session changed. Try again.'
const networkFailure = 'Couldn’t connect. Try again.'

type ActiveCall = {
    controller: AbortController
    scopeReset: boolean
    disposed: boolean
}

export function createProjectRemovalHandlers(
    gateway: AttachmentGateway,
    files: HostFileOperations | undefined,
) {
    const active = new Set<ActiveCall>()
    let disposed = false
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const stop = gateway.onReset(() => {
        for (const call of active) {
            call.scopeReset = true
            call.controller.abort()
        }
    })

    return {
        actions: projectRemovalActions,
        dispose() {
            disposed = true
            stop()
            for (const call of active) {
                call.disposed = true
                call.controller.abort()
            }
        },
        async handle(action: string, args: Record<string, unknown> = {}): Promise<unknown> {
            if (action === 'downloadProjectFile') return downloadProjectFile(args)
            if (action === 'removeProjectFile') return removeProjectFile(args)
            if (action === 'removeProject') return removeProject(args)
            throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
        },
    }

    async function downloadProjectFile(args: Record<string, unknown>): Promise<ProjectFileDownloadReceipt> {
        const scope = openScope(gateway, args)
        const input = downloadProjectFileInputOf(args)
        const save = files?.save
        if (!save) throw new ProjectProblem('This device cannot save project files.')
        if (input.signal?.aborted) throw cancelled(input.signal, 'downloadProjectFile')
        return runScoped('downloadProjectFile', scope, input.signal, async (signal, clearTimer) => {
            const maxFileBytes = await loadFileLimit(scope, signal)
            const path = projectPath(
                scope.spaceId,
                input.projectId,
                `/files/${encodeURIComponent(input.fileId)}?download=true`,
            )
            const response = await send(gateway, scope, 'GET', path, '*/*', signal)
            ensureScope(gateway, scope)
            if (!response.ok) throw await refused(response, 'downloadProjectFile', 'file', signal)
            if (response.status !== 200) throw new ProjectProblem('The server’s file could not be read.')
            const declared = contentLengthOf(response.headers.get('content-length'))
            if (declared !== null && declared > maxFileBytes) {
                throw new ApiError(413, oversizeProblem(maxFileBytes).problem, 'too_large')
            }
            const contentType = mediaTypeOf(response.headers.get('content-type'))
            const disposition = dispositionOf(response.headers.get('content-disposition'))
            if (contentType === 'text/html' && disposition !== 'attachment') {
                throw new ProjectProblem('This file cannot be shown on this server.')
            }
            const bytes = await readBoundedDownloadBytes(response, maxFileBytes, signal)
            ensureScope(gateway, scope)
            if (signal.aborted) throw cancelled(input.signal, 'downloadProjectFile')
            clearTimer()
            const name = resolveSavedFileName(response.headers.get('content-disposition'), input.fallbackName)
            await save({ name, contentType, bytes })
            ensureScope(gateway, scope)
            if (input.signal?.aborted) throw cancelled(input.signal, 'downloadProjectFile')
            return {
                projectId: input.projectId,
                fileId: input.fileId,
                name,
                contentType,
                size: bytes.byteLength,
                receipt: `Saved ${name}.`,
            }
        })
    }

    async function removeProjectFile(args: Record<string, unknown>): Promise<RemovedProjectFile> {
        const scope = openScope(gateway, args)
        const input = removeProjectFileInputOf(args)
        if (input.signal?.aborted) throw cancelled(input.signal, 'removeProjectFile')
        return runScoped('removeProjectFile', scope, input.signal, async (signal) => {
            const path = projectPath(scope.spaceId, input.projectId, `/files/${encodeURIComponent(input.fileId)}`)
            const response = await send(gateway, scope, 'DELETE', path, 'application/json', signal)
            ensureScope(gateway, scope)
            if (!response.ok) throw await refused(response, 'removeProjectFile', 'file', signal)
            if (response.status !== 204) throw new ProjectProblem('The server’s answer could not be read.')
            return { projectId: input.projectId, fileId: input.fileId, removed: true }
        })
    }

    async function removeProject(args: Record<string, unknown>): Promise<RemovedProject> {
        const scope = openScope(gateway, args)
        const input = removeProjectInputOf(args)
        if (input.signal?.aborted) throw cancelled(input.signal, 'removeProject')
        return runScoped('removeProject', scope, input.signal, async (signal) => {
            const path = projectPath(scope.spaceId, input.projectId, '') + (args.includeBoard === true ? '?includeBoard=true' : '')
            const response = await send(gateway, scope, 'DELETE', path, 'application/json', signal)
            ensureScope(gateway, scope)
            if (!response.ok) throw await refused(response, 'removeProject', 'project', signal)
            if (response.status !== 204) throw new ProjectProblem('The server’s answer could not be read.')
            return { projectId: input.projectId, removed: true }
        })
    }

    async function loadFileLimit(scope: AttachmentScope, signal: AbortSignal): Promise<number> {
        const response = await send(
            gateway,
            scope,
            'GET',
            `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/rules`,
            'application/json',
            signal,
        )
        ensureScope(gateway, scope)
        if (!response.ok) throw await refused(response, 'downloadProjectFile', 'rules', signal)
        if (response.status !== 200) throw new ProjectProblem('The server’s file rules could not be read.')
        if (mediaTypeOf(response.headers.get('content-type')) !== 'application/json') {
            throw new ProjectProblem('The server’s file rules could not be read.')
        }
        const declared = contentLengthOf(response.headers.get('content-length'))
        if (declared !== null && declared > projectRulesMaxBytes) {
            throw new ProjectProblem('The server’s file rules could not be read.')
        }
        let rawBytes: Uint8Array
        try {
            rawBytes = await response.bytes(projectRulesMaxBytes, signal)
        } catch (error) {
            if (error instanceof Error && /larger than the limit/.test(error.message)) {
                throw new ProjectProblem('The server’s file rules could not be read.')
            }
            throw error
        }
        if (rawBytes.byteLength > projectRulesMaxBytes) {
            throw new ProjectProblem('The server’s file rules could not be read.')
        }
        const limit = readFileRulesBytes(rawBytes)
        ensureScope(gateway, scope)
        return limit
    }

    async function runScoped<T>(
        action: ProjectRemovalAction,
        scope: AttachmentScope,
        callerSignal: AbortSignal | undefined,
        work: (signal: AbortSignal, clearTimer: () => void) => Promise<T>,
    ): Promise<T> {
        if (disposed) throw cancelled(undefined, action)
        if (callerSignal?.aborted) throw cancelled(callerSignal, action)
        const entry: ActiveCall = {
            controller: new AbortController(),
            scopeReset: false,
            disposed: false,
        }
        let timedOut = false
        let completed = false
        const onCallerAbort = () => entry.controller.abort(callerSignal?.reason)
        active.add(entry)
        callerSignal?.addEventListener('abort', onCallerAbort, { once: true })
        const timer = setTimeout(() => {
            timedOut = true
            entry.controller.abort()
        }, timeoutMs)
        const clearTimer = () => clearTimeout(timer)
        try {
            const result = await work(entry.controller.signal, clearTimer)
            ensureScope(gateway, scope)
            completed = true
            return result
        } catch (error) {
            if (entry.scopeReset || error instanceof AttachmentScopeChanged) {
                throw new Error(sessionChanged)
            }
            ensureScope(gateway, scope)
            if (timedOut) throw new ApiError(0, 'The request ran out of time.')
            if (callerSignal?.aborted) throw cancelled(callerSignal, action)
            if (entry.disposed) throw cancelled(undefined, action)
            if (isAbort(error)) throw new ApiError(0, 'The request ran out of time.')
            if (error instanceof TypeError) throw new ApiError(0, networkFailure)
            throw error
        } finally {
            clearTimeout(timer)
            active.delete(entry)
            callerSignal?.removeEventListener('abort', onCallerAbort)
            // Drops an unread or refused body stream without leaving a reader open.
            if (!completed) entry.controller.abort()
        }
    }
}

async function send(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    method: 'GET' | 'DELETE',
    path: string,
    accept: string,
    signal: AbortSignal,
): Promise<AttachmentFetchResponse> {
    ensureScope(gateway, scope)
    const auth = await observe(signal, gateway.authorize(scope, method))
    ensureScope(gateway, scope)
    if (!auth) throw new ApiError(401, 'Sign in before continuing.')
    if (auth.credentials !== 'include' && auth.credentials !== 'omit') {
        throw new Error('The request could not be sent.')
    }
    const headers = new Headers()
    headers.set('Accept', accept)
    if (auth.bearer) {
        safeHeader(auth.bearer)
        headers.set('Authorization', `Bearer ${auth.bearer}`)
    } else if (method !== 'GET') {
        if (!auth.antiforgery) throw new Error('DroverHand did not issue a request token.')
        safeHeader(auth.antiforgery)
        headers.set('X-XSRF-TOKEN', auth.antiforgery)
    }
    if (!auth.bearer && auth.cookie) {
        safeHeader(auth.cookie)
        headers.set('Cookie', auth.cookie)
    }
    const url = apiUrl(scope.origin, path)
    try {
        const response = await observe(
            signal,
            gateway.fetch(url, {
                method,
                headers,
                redirect: 'manual',
                credentials: auth.credentials,
                signal,
            }),
        )
        if (
            response.type === 'opaqueredirect' ||
            response.status === 0 ||
            (response.status >= 300 && response.status < 400)
        ) {
            throw new ApiError(0, 'The server redirected the request.')
        }
        return response
    } catch (error) {
        if (isAbort(error) || error instanceof ApiError || error instanceof AttachmentScopeChanged) throw error
        if (error instanceof TypeError) throw new ApiError(0, networkFailure)
        if (error instanceof Error) throw error
        throw new ApiError(0, networkFailure)
    }
}

async function readBoundedDownloadBytes(
    response: AttachmentFetchResponse,
    limit: number,
    signal: AbortSignal,
): Promise<Uint8Array> {
    let bytes: Uint8Array
    try {
        bytes = await response.bytes(limit, signal)
    } catch (error) {
        if (error instanceof Error && /larger than the limit/.test(error.message)) {
            throw new ApiError(413, oversizeProblem(limit).problem, 'too_large')
        }
        throw error
    }
    if (bytes.byteLength > limit) {
        throw new ApiError(413, oversizeProblem(limit).problem, 'too_large')
    }
    return bytes
}

async function refused(
    response: AttachmentFetchResponse,
    action: ProjectRemovalAction,
    target: 'rules' | 'file' | 'project',
    signal: AbortSignal,
): Promise<ApiError> {
    const status = response.status
    const type = response.headers.get('content-type') ?? ''
    const declared = contentLengthOf(response.headers.get('content-length'))
    if (
        (type.includes('application/problem+json') || type.includes('application/json')) &&
        (declared === null || declared <= projectProblemMaxBytes)
    ) {
        try {
            const rawBytes = await response.bytes(projectProblemMaxBytes, signal)
            const rawText = decodeUtf8(rawBytes, () => new Error('invalid problem'))
            const parsed = JSON.parse(rawText) as unknown
            const record =
                parsed && typeof parsed === 'object' && !Array.isArray(parsed)
                    ? (parsed as Record<string, unknown>)
                    : {}
            const title = typeof record.title === 'string' && record.title.trim() ? record.title.trim() : null
            const reason = typeof record.refusal === 'string' ? record.refusal : undefined
            if (title && !isGenericRefusal(status, title)) return new ApiError(status, title, reason)
        } catch (error) {
            if (signal.aborted) throw error
            // Fall through to the plain status refusal.
        }
    }
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 403) return new ApiError(403, forbiddenMessage(action))
    if (status === 404) return new ApiError(404, notFoundMessage(action, target))
    if (status === 409) {
        return new ApiError(
            409,
            action === 'removeProject'
                ? 'That project changed. Reload and try again.'
                : 'That project file changed. Reload and try again.',
        )
    }
    return new ApiError(status, `The server refused the request (${status}).`)
}

function isGenericRefusal(status: number, title: string): boolean {
    return (
        title === 'Unauthorized' ||
        title === 'Forbidden' ||
        title === 'Not Found' ||
        title === 'Conflict' ||
        title === `The server refused the request (${status}).`
    )
}

function forbiddenMessage(action: ProjectRemovalAction): string {
    if (action === 'downloadProjectFile') return 'You cannot download project files in this space.'
    if (action === 'removeProjectFile') return 'Only owners and admins of this space can remove project files.'
    return 'Only owners and admins of this space can remove projects.'
}

function notFoundMessage(action: ProjectRemovalAction, target: 'rules' | 'file' | 'project'): string {
    if (target === 'rules') return 'That space is no longer available.'
    if (action === 'removeProject') return 'That project is not available.'
    return 'That project file is not available.'
}

function openScope(gateway: AttachmentGateway, args: Record<string, unknown>): AttachmentScope {
    const scope = gateway.scope()
    if (!scope || !scope.userId || !scope.email || !Number.isSafeInteger(scope.generation) || scope.generation < 0) {
        throw new Error('Choose an account and a space first.')
    }
    if (!isUuid(scope.spaceId) || scope.spaceId === emptyId) {
        throw new Error('This request belongs to another space.')
    }
    const origin = parseOrigin(scope.origin)
    if (origin !== scope.origin) throw new Error('The server address is only the origin.')
    if (typeof args.account === 'string' && args.account !== scope.email && args.account !== scope.userId) {
        throw new Error('This request belongs to another account.')
    }
    if (args.account !== undefined && typeof args.account !== 'string') {
        throw new Error('Choose an account and a space first.')
    }
    if (typeof args.space === 'string' && args.space !== scope.spaceId) {
        throw new Error('This request belongs to another space.')
    }
    if (args.space !== undefined && typeof args.space !== 'string') {
        throw new Error('Choose an account and a space first.')
    }
    return scope
}

function ensureScope(gateway: AttachmentGateway, scope: AttachmentScope) {
    const current = gateway.scope()
    if (!current || !sameScope(current, scope)) throw new Error(sessionChanged)
}

function projectPath(spaceId: string, projectId: string, rest: string): string {
    return `/api/spaces/${encodeURIComponent(spaceId)}/projects/${encodeURIComponent(projectId)}${rest}`
}

function safeHeader(value: string) {
    if (!value || /[\0\r\n]/.test(value)) throw new Error('The request could not be sent.')
}

function cancelled(signal: AbortSignal | undefined, action: ProjectRemovalAction): Error {
    const reason = signal?.reason
    if (
        reason instanceof Error &&
        reason.name === 'AbortError' &&
        reason.message &&
        reason.message !== 'This operation was aborted'
    ) {
        return reason
    }
    const error = new Error(
        action === 'downloadProjectFile'
            ? 'The download was cancelled.'
            : action === 'removeProjectFile'
              ? 'Removing the project file was cancelled.'
              : 'Removing the project was cancelled.',
    )
    error.name = 'AbortError'
    return error
}

function observe<T>(signal: AbortSignal, work: Promise<T>): Promise<T> {
    if (signal.aborted) {
        work.catch(() => {})
        return Promise.reject(abortError())
    }
    return new Promise((resolve, reject) => {
        const onAbort = () => reject(abortError())
        signal.addEventListener('abort', onAbort, { once: true })
        work.then(resolve, reject).finally(() => signal.removeEventListener('abort', onAbort))
    })
}

function abortError(): Error {
    const error = new Error('The request was cancelled.')
    error.name = 'AbortError'
    return error
}
