// Bounded conversation export and other files the server builds. The JSON session helper
// cannot carry a Markdown file or an archive, so this uses the same authorize and bounded fetch ports as attachments.
// Screens receive a receipt, never the conversation text.

import type { AttachmentFetchResponse, AttachmentGateway } from './attachmentHandlers.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import { threadIdOf } from './conversation.ts'
import { ApiError, isAbort } from './http.ts'
import { apiUrl } from './origin.ts'
import { sameScope, type AttachmentScope } from './attachmentBounds.ts'

export const conversationExportActions = ['export'] as const

/** Client bound for one exported conversation. Matches the self-hosted file cap. */
export const conversationExportLimit = 25 * 1024 * 1024

const formats = new Set(['markdown', 'json'])

export async function exportConversation(
    gateway: AttachmentGateway,
    files: HostFileOperations | undefined,
    args: Record<string, unknown> = {},
): Promise<string | null> {
    const threadId = threadIdOf(args)
    const format = formatOf(args)
    return saveDownload(gateway, files, {
        path: `threads/${encodeURIComponent(threadId)}/export?format=${encodeURIComponent(format)}`,
        limit: conversationExportLimit,
        cannotSave: 'This device cannot save the conversation.',
        missing: 'That conversation is not available.',
        tooLarge: 'The conversation is too large to save.',
        unreadable: 'The server’s conversation file could not be read.',
        accepts: (type) => acceptedType(format, type),
        contentType: fallbackType(format),
        fallbackName: format === 'json' ? 'conversation.json' : 'conversation.md',
    })
}

/** One file the server builds for this space, saved on the device. */
export type Download = {
    path: string
    limit: number
    cannotSave: string
    missing: string
    tooLarge: string
    unreadable: string
    accepts: (type: string) => boolean
    contentType: string
    fallbackName: string
    /** Names the saved file instead of the server's name. */
    name?: string
}

export async function saveDownload(
    gateway: AttachmentGateway,
    files: HostFileOperations | undefined,
    file: Download,
): Promise<string> {
    if (!files?.save) throw new Error(file.cannotSave)
    const scope = openScope(gateway)
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const controller = new AbortController()
    const stop = () => controller.abort()
    const unsubscribe = gateway.onReset(stop)
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    try {
        const response = await send(
            gateway,
            scope,
            `/api/spaces/${encodeURIComponent(scope.spaceId)}/${file.path}`,
            controller.signal,
        )
        if (response.status === 404) throw new ApiError(404, file.missing)
        if (!response.ok) throw await refused(response)
        const declared = contentLength(response.headers.get('content-length'))
        if (declared !== null && declared > file.limit) throw new ApiError(413, file.tooLarge)
        const type = mediaType(response.headers.get('content-type') ?? '')
        if (!file.accepts(type)) throw new Error(file.unreadable)
        let bytes: Uint8Array
        try {
            bytes = await response.bytes(file.limit, controller.signal)
        } catch (error) {
            if (error instanceof Error && /larger than the limit/.test(error.message)) {
                throw new ApiError(413, file.tooLarge)
            }
            throw error
        }
        if (bytes.byteLength > file.limit) throw new ApiError(413, file.tooLarge)
        ensure(gateway, scope)
        const name = file.name ?? safeName(fileNameOf(response.headers.get('content-disposition')), file.fallbackName)
        await files.save({ name, contentType: type || file.contentType, bytes })
        ensure(gateway, scope)
        return `Saved ${name}.`
    } catch (error) {
        throw settle(error, gateway, scope)
    } finally {
        clearTimeout(timer)
        unsubscribe()
    }
}

function formatOf(args: Record<string, unknown>): 'markdown' | 'json' {
    if (args.format == null || args.format === '') return 'markdown'
    if (args.format === 'markdown' || args.format === 'json') return args.format
    throw new Error("format is 'markdown' or 'json'.")
}

function openScope(gateway: AttachmentGateway): AttachmentScope {
    const scope = gateway.scope()
    if (!scope) throw new Error('Choose an account and a space first.')
    return scope
}

function ensure(gateway: AttachmentGateway, scope: AttachmentScope) {
    const current = gateway.scope()
    if (!current || !sameScope(current, scope)) throw new Error('The session changed. Try again.')
}

async function send(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    path: string,
    signal: AbortSignal,
): Promise<AttachmentFetchResponse> {
    ensure(gateway, scope)
    const auth = await gateway.authorize(scope, 'GET')
    ensure(gateway, scope)
    if (!auth) throw new Error('Sign in before continuing.')
    const headers = new Headers()
    headers.set('Accept', '*/*')
    if (auth.bearer) headers.set('Authorization', `Bearer ${auth.bearer}`)
    if (!auth.bearer && auth.cookie) headers.set('Cookie', auth.cookie)
    const url = apiUrl(scope.origin, path)
    try {
        const response = await gateway.fetch(url, {
            method: 'GET',
            headers,
            redirect: 'manual',
            credentials: auth.credentials,
            signal,
        })
        if (response.type === 'opaqueredirect' || response.status === 0 || (response.status >= 300 && response.status < 400)) {
            throw new ApiError(0, 'The server redirected the request.')
        }
        return response
    } catch (error) {
        if (isAbort(error) || error instanceof ApiError) throw error
        if (error instanceof TypeError) throw new Error('Couldn’t connect. Try again.')
        if (error instanceof Error) throw error
        throw new Error('Couldn’t connect. Try again.')
    }
}

async function refused(response: AttachmentFetchResponse): Promise<ApiError> {
    const type = response.headers.get('content-type') ?? ''
    if (!type.includes('application/problem+json') && !type.includes('application/json')) {
        return new ApiError(response.status, `The server refused the request (${response.status}).`)
    }
    let value: unknown
    try {
        value = JSON.parse(await response.text())
    } catch {
        return new ApiError(response.status, `The server refused the request (${response.status}).`)
    }
    const record = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
    const title =
        typeof record.title === 'string' && record.title
            ? record.title
            : `The server refused the request (${response.status}).`
    const reason = typeof record.refusal === 'string' ? record.refusal : undefined
    return new ApiError(response.status, title, reason)
}

function settle(error: unknown, gateway: AttachmentGateway, scope: AttachmentScope): unknown {
    try {
        ensure(gateway, scope)
    } catch (changed) {
        return changed
    }
    return error
}

function acceptedType(format: 'markdown' | 'json', type: string): boolean {
    if (!type) return true
    if (format === 'json') return type === 'application/json' || type === 'text/plain'
    return type === 'text/markdown' || type === 'text/plain' || type === 'text/x-markdown'
}

function fallbackType(format: 'markdown' | 'json'): string {
    return format === 'json' ? 'application/json' : 'text/markdown'
}

function mediaType(value: string): string {
    return value.split(';', 1)[0]?.trim().toLowerCase() || ''
}

function contentLength(value: string | null): number | null {
    if (!value || !/^(0|[1-9]\d*)$/.test(value)) return null
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) ? parsed : null
}

function fileNameOf(value: string | null): string | null {
    if (!value) return null
    const star = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(value)
    if (star?.[1]) {
        try {
            const name = decodeURIComponent(star[1].trim())
            return name && name.length <= 200 && !/[\0\r\n]/.test(name) ? name : null
        } catch {
            return null
        }
    }
    const plain = /filename="([^"]*)"/.exec(value) ?? /filename=([^;]+)/.exec(value)
    const raw = plain?.[1]?.trim().replace(/^"|"$/g, '')
    if (!raw || raw.length > 200 || /[\0\r\n]/.test(raw)) return null
    return raw
}

function safeName(name: string | null, fallback: string): string {
    if (!name) return fallback
    const base = name.replace(/\\/g, '/').split('/').pop() ?? ''
    const cleaned = base.replace(/[^\w.\- ()]/g, '').trim()
    if (!cleaned || cleaned === '.' || cleaned === '..') return fallback
    return cleaned
}
