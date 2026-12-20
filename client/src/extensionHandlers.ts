// Shared TypeScript transport for tools.extensions:
// ListExtensions, PreviewExtension, ImportExtension, ConnectExtension, and RemoveExtension.
//
// Each action sends at most one HTTP request with no automatic retries. Import requires an
// explicit, single-use review of the exact extension text within the same session and space.
// Connection secrets pass through into one request body; nothing here persists, logs, returns,
// or echoes secret settings, header values, or arbitrary server text on connect failures.

import {
    AttachmentScopeChanged,
    bindFileHandle,
    sameScope,
    type AttachmentScope,
    type ScopedFileHandle,
} from './attachmentBounds.ts'
import type { AttachmentGateway } from './attachmentHandlers.ts'
import {
    isFileHandle,
    isPickProblem,
    type HostFileOperations,
    type HostPickResult,
} from './attachmentHost.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ApiError, isAbort } from './http.ts'
import {
    connectExtensionBodyOf,
    decodeExtensionFileBytes,
    extensionFileMaxBytes,
    extensionIdOf,
    ExtensionProblem,
    readExtensionList,
    readExtensionPreview,
    readExtensionSummary,
    safeExtensionFileName,
    validateExtensionText,
    type ExtensionPreview,
    type ExtensionSummary,
} from './extensions.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const extensionActions = [
    'extensions',
    'previewExtension',
    'importExtension',
    'connectExtension',
    'removeExtension',
] as const

export type ExtensionAction = (typeof extensionActions)[number]

/** The review and mutating actions. Only owners and admins of the space may use them. */
export const extensionWrites = [
    'previewExtension',
    'importExtension',
    'connectExtension',
    'removeExtension',
] as const

type StagedExtensionImport = {
    reviewId: string
    scope: AttachmentScope
    packageText: string
    canImport: boolean
}

const sessionChanged = 'The session changed. Try again.'
const networkFailure = 'Couldn’t connect. Try again.'
const oversizeFile = 'This file is larger than an extension file can be (256 KB).'
const alreadyInstalledMessage = 'This extension is already installed in this space.'

const knownConnectBadRequests = new Set<string>([
    'Already connected.',
    'Check the connection settings and confirm any local address.',
    'Tool connections are turned off on this server.',
])

const knownTransportErrors = new Set<string>([
    'The request ran out of time.',
    'The server redirected the request.',
])

export function createExtensionHandlers(
    gateway: AttachmentGateway,
    httpFactory: () => ScopedHttp,
    files?: HostFileOperations,
) {
    let staged: StagedExtensionImport | null = null
    let reviewSeq = 0
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const stop = gateway.onReset(() => {
        staged = null
    })

    return {
        actions: extensionActions,
        dispose() {
            stop()
            staged = null
        },
        async handle(action: string, args: Record<string, unknown> = {}): Promise<unknown> {
            if (action === 'extensions') return listExtensions()
            if (action === 'previewExtension') return previewExtension(args)
            if (action === 'importExtension') return importExtension(args)
            if (action === 'connectExtension') return connectExtension(args)
            if (action === 'removeExtension') return removeExtension(args)
            throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
        },
    }

    async function listExtensions(): Promise<ExtensionSummary[]> {
        const scope = openScope(gateway)
        const http = httpFactory()
        try {
            const value = await call(http, 'GET', extensionsPath(scope.spaceId, ''))
            ensureScope(gateway, scope)
            return readExtensionList(value)
        } catch (error) {
            throw settle(error, gateway, scope, 'extensions')
        }
    }

    async function previewExtension(args: Record<string, unknown>): Promise<ExtensionPreview | null> {
        const scope = openScope(gateway)
        rejectRemoteAddress(args)
        const signal = args.signal
        if (signal !== undefined && !(signal instanceof AbortSignal)) {
            throw new ExtensionProblem('The cancel signal could not be read.')
        }
        if (signal?.aborted) return null
        const source = await resolvePackageSource(scope, args, signal)
        if (source === null || signal?.aborted) return null
        const packageText = validateExtensionText(source.raw)
        ensureScope(gateway, scope)
        // Clear any earlier staged preview before requesting a new review so a failure cannot leave stale state.
        staged = null
        const http = httpFactory()
        try {
            const value = await call(
                http,
                'POST',
                extensionsPath(scope.spaceId, '/preview'),
                { package: packageText },
            )
            ensureScope(gateway, scope)
            if (signal?.aborted) return null
            const reviewId = `extension-import-${++reviewSeq}`
            const preview = readExtensionPreview(value, reviewId, source.fileName)
            staged = {
                reviewId,
                scope,
                packageText,
                canImport: preview.canImport,
            }
            signal?.addEventListener('abort', () => {
                if (staged?.reviewId === reviewId) staged = null
            }, { once: true })
            return preview
        } catch (error) {
            if (signal?.aborted) return null
            throw settle(error, gateway, scope, 'previewExtension')
        }
    }

    async function importExtension(args: Record<string, unknown>): Promise<ExtensionSummary> {
        const scope = openScope(gateway)
        rejectRemoteAddress(args)
        if (args.handle !== undefined || args.source !== undefined) {
            throw new ExtensionProblem('Preview the extension file before importing it.')
        }
        if (args.confirmed !== true) {
            throw new ExtensionProblem('Review and confirm the extension before importing it.')
        }
        const reviewId = typeof args.reviewId === 'string' && args.reviewId ? args.reviewId : null
        if (!reviewId) {
            throw new ExtensionProblem('Preview the extension file before importing it.')
        }
        const current = staged
        if (!current || current.reviewId !== reviewId) {
            throw new ExtensionProblem('Preview the extension file again before importing it.')
        }
        if (!sameScope(current.scope, scope)) {
            staged = null
            throw new Error(sessionChanged)
        }
        if (args.package !== undefined) {
            if (typeof args.package !== 'string' || args.package !== current.packageText) {
                throw new ExtensionProblem('The extension file changed. Preview it again before importing it.')
            }
        }
        if (!current.canImport) {
            throw new ExtensionProblem(alreadyInstalledMessage)
        }
        // Consume before the POST. A second tap or a lost response must not import twice.
        staged = null
        const packageText = validateExtensionText(current.packageText)
        const http = httpFactory()
        try {
            const value = await call(
                http,
                'POST',
                extensionsPath(scope.spaceId, ''),
                { package: packageText },
            )
            ensureScope(gateway, scope)
            return readExtensionSummary(value)
        } catch (error) {
            throw settle(error, gateway, scope, 'importExtension')
        }
    }

    async function connectExtension(args: Record<string, unknown>): Promise<ExtensionSummary> {
        const scope = openScope(gateway)
        const extensionId = extensionIdOf(args)
        const body = connectExtensionBodyOf(args)
        const http = httpFactory()
        try {
            const value = await call(
                http,
                'POST',
                extensionsPath(scope.spaceId, `/${encodeURIComponent(extensionId)}/connection`),
                body,
            )
            ensureScope(gateway, scope)
            return readExtensionSummary(value)
        } catch (error) {
            throw settle(error, gateway, scope, 'connectExtension')
        }
    }

    async function removeExtension(args: Record<string, unknown>): Promise<undefined> {
        const scope = openScope(gateway)
        const extensionId = extensionIdOf(args)
        const http = httpFactory()
        try {
            await call(
                http,
                'DELETE',
                extensionsPath(scope.spaceId, `/${encodeURIComponent(extensionId)}`),
            )
            ensureScope(gateway, scope)
            staged = null
            return undefined
        } catch (error) {
            throw settle(error, gateway, scope, 'removeExtension')
        }
    }

    async function resolvePackageSource(
        scope: AttachmentScope,
        args: Record<string, unknown>,
        signal?: AbortSignal,
    ): Promise<{ raw: string; fileName?: string } | null> {
        if (args.source !== undefined && args.source !== 'file' && args.source !== 'text') {
            throw new ExtensionProblem("source is 'text' or 'file'.")
        }
        const hasText = args.package !== undefined && args.package !== null
        const wantsFile = args.source === 'file' || args.handle !== undefined
        if (hasText && wantsFile) {
            throw new ExtensionProblem('Choose either an extension file or pasted text, not both.')
        }
        if (hasText) {
            if (typeof args.package !== 'string') {
                throw new ExtensionProblem('Choose a valid DroverHand extension file.')
            }
            return { raw: args.package }
        }
        if (!wantsFile) {
            throw new ExtensionProblem('Choose an extension file or paste its text first.')
        }
        const picked = await pickExtensionHandle(args)
        const current = gateway.scope()
        if (signal?.aborted || !current || !sameScope(scope, current)) {
            if (isFileHandle(picked)) await Promise.resolve(picked.release()).catch(() => {})
            if (signal?.aborted) return null
            throw new Error(sessionChanged)
        }
        if (picked === null) return null
        if (isPickProblem(picked)) throw new ExtensionProblem(picked.problem)
        if (!isFileHandle(picked)) throw new ExtensionProblem('The extension file could not be read.')
        const bound = bindFileHandle(picked, scope, () => gateway.scope())
        const controller = new AbortController()
        const cancel = () => controller.abort()
        signal?.addEventListener('abort', cancel)
        const unsubscribe = gateway.onReset(cancel)
        const timer = setTimeout(() => controller.abort(), timeoutMs)
        try {
            if (!Number.isSafeInteger(bound.size) || bound.size < 0) {
                throw new ExtensionProblem('The extension file could not be read.')
            }
            if (bound.size > extensionFileMaxBytes) {
                throw new ExtensionProblem(oversizeFile)
            }
            const bytes = await readBoundedHandle(bound, extensionFileMaxBytes, controller.signal)
            ensureScope(gateway, scope)
            const raw = decodeExtensionFileBytes(bytes)
            const fileName = safeExtensionFileName(bound.name)
            return fileName ? { raw, fileName } : { raw }
        } catch (error) {
            if (signal?.aborted) return null
            throw settle(error, gateway, scope, 'previewExtension')
        } finally {
            clearTimeout(timer)
            signal?.removeEventListener('abort', cancel)
            unsubscribe()
            await Promise.resolve(bound.release()).catch(() => {})
        }
    }

    async function pickExtensionHandle(args: Record<string, unknown>): Promise<HostPickResult> {
        if (args.handle !== undefined) {
            if (!isFileHandle(args.handle)) throw new ExtensionProblem('The extension file could not be read.')
            return args.handle
        }
        if (!files?.pick) throw new ExtensionProblem('This device cannot choose an extension file.')
        const ticket = typeof args.ticket === 'number' && Number.isSafeInteger(args.ticket) ? args.ticket : undefined
        return files.pick({ ticket, purpose: 'attachment' })
    }
}

function rejectRemoteAddress(args: Record<string, unknown>) {
    if ('url' in args && args.url !== undefined && args.url !== null) {
        throw new ExtensionProblem('Import an extension from a local file or pasted text, not a web address.')
    }
}

function openScope(gateway: AttachmentGateway): AttachmentScope {
    const scope = gateway.scope()
    if (!scope) throw new Error('Choose an account and a space first.')
    return scope
}

function ensureScope(gateway: AttachmentGateway, scope: AttachmentScope) {
    const current = gateway.scope()
    if (!current || !sameScope(current, scope)) throw new Error(sessionChanged)
}

function settle(
    error: unknown,
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    action: ExtensionAction,
): unknown {
    if (error instanceof AttachmentScopeChanged) return new Error(sessionChanged)
    try {
        ensureScope(gateway, scope)
    } catch (changed) {
        return changed
    }
    if (isAbort(error)) return new ApiError(0, 'The request ran out of time.')
    return safely(error, action)
}

async function call(
    http: ScopedHttp,
    method: string,
    path: string,
    body?: unknown,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const result = await http.request(method, path, body)
    if (result.status === 0 || result.status >= 400) {
        throw new ApiError(result.status, `The server refused the request (${result.status}).`)
    }
    return result.value
}

function safely(error: unknown, action: ExtensionAction): unknown {
    const status = error instanceof ApiError ? error.status : 0
    // Never pass through arbitrary server, proxy, or remote tool-server text on connect writes,
    // which carry secret settings and header values that a downstream error could echo.
    if (action === 'connectExtension') {
        if (status === 401) return new ApiError(401, 'Sign in before continuing.')
        if (status === 403) return new ApiError(403, forbiddenMessage(action))
        if (status === 404) return new ApiError(404, notFoundMessage(action))
        if (status === 409) {
            return new ApiError(409, 'That extension changed while connecting. Reload and try again.')
        }
        if (status === 503) return new ApiError(503, 'The server cannot connect this extension right now.')
        if (error instanceof ApiError && status === 400 && knownConnectBadRequests.has(error.message)) {
            return new ApiError(400, error.message)
        }
        if (error instanceof ApiError && status === 0 && knownTransportErrors.has(error.message)) {
            return new ApiError(0, error.message)
        }
        if (error instanceof TypeError || (error instanceof Error && error.message === networkFailure)) {
            return new ApiError(0, networkFailure)
        }
        if (error instanceof ExtensionProblem) return error
        return new ApiError(status, 'The server refused the request.')
    }
    if (!(error instanceof Error)) return error
    if (error instanceof TypeError) return new ApiError(0, networkFailure)
    if (status === 403 && isGenericRefusal(403, error.message)) {
        return new ApiError(403, forbiddenMessage(action))
    }
    if (status === 404 && isGenericRefusal(404, error.message)) {
        return new ApiError(404, notFoundMessage(action))
    }
    if (status === 409 && isGenericRefusal(409, error.message)) {
        return new ApiError(
            409,
            action === 'removeExtension'
                ? 'That extension changed while removing it. Reload and try again.'
                : 'That extension changed. Reload and try again.',
        )
    }
    return error
}

function isGenericRefusal(status: number, message: string): boolean {
    const trimmed = message.trim()
    return (
        !trimmed ||
        trimmed === 'Forbidden' ||
        trimmed === 'Not Found' ||
        trimmed === 'Conflict' ||
        trimmed === `The server refused the request (${status}).`
    )
}

function forbiddenMessage(action: ExtensionAction): string {
    if (action === 'extensions') return 'You cannot view extensions in this space.'
    return 'Only owners and admins of this space can manage extensions.'
}

function notFoundMessage(action: ExtensionAction): string {
    if (action === 'connectExtension' || action === 'removeExtension') {
        return 'That extension or space is no longer available.'
    }
    return 'That space is no longer available.'
}

async function readBoundedHandle(
    handle: ScopedFileHandle,
    limit: number,
    signal: AbortSignal,
): Promise<Uint8Array> {
    const chunks: Uint8Array[] = []
    let total = 0
    for await (const chunk of handle.read(signal)) {
        total += chunk.byteLength
        if (total > limit) throw new ExtensionProblem(oversizeFile)
        chunks.push(chunk)
    }
    const bytes = new Uint8Array(total)
    let offset = 0
    for (const chunk of chunks) {
        bytes.set(chunk, offset)
        offset += chunk.byteLength
    }
    return bytes
}

function extensionsPath(spaceId: string, rest: string): string {
    return `/api/spaces/${encodeURIComponent(spaceId)}/extensions${rest}`
}
