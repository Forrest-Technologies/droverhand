// Shared TypeScript transport for bot file export, import preview, and import.
// Maps ExportBot, PreviewBotImport, and ImportBot against backend/drover/bots/routes.py
// using the existing HostFileOperations ports (pick and save) and session-bound scopes.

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
import { botIdOf } from './botLifecycle.ts'
import type { Bot } from './client.ts'
import { ApiError, isAbort } from './http.ts'
import {
    botExportFileName,
    botFileMaxBytes,
    BotTransferProblem,
    decodeBotFileBytes,
    readBotFile,
    readBotImportPreview,
    readImportedBot,
    safePickedFileName,
    serializeBotFile,
    validateBotFileText,
    type BotExportReceipt,
    type BotImportPreview,
} from './botTransfer.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const botTransferActions = [
    'exportBot',
    'previewBotImport',
    'importBot',
] as const

export type BotTransferAction = (typeof botTransferActions)[number]

type StagedBotImport = {
    reviewId: string
    scope: AttachmentScope
    file: string
    canImport: boolean
}

const sessionChanged = 'The session changed. Try again.'
const oversizeFile = 'This file is larger than a bot file can be (256 KB).'
const noModelMessage = 'No model is available for this bot yet. Connect a model, then import this.'

export function createBotTransferHandlers(
    gateway: AttachmentGateway,
    httpFactory: () => ScopedHttp,
    files: HostFileOperations | undefined,
) {
    let staged: StagedBotImport | null = null
    let reviewSeq = 0
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const stop = gateway.onReset(() => {
        staged = null
    })

    return {
        actions: botTransferActions,
        dispose() {
            stop()
            staged = null
        },
        async handle(action: string, args: Record<string, unknown> = {}): Promise<unknown> {
            if (action === 'exportBot') return exportBot(args)
            if (action === 'previewBotImport') return previewBotImport(args)
            if (action === 'importBot') return importBot(args)
            throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
        },
    }

    async function exportBot(args: Record<string, unknown>): Promise<BotExportReceipt> {
        const scope = openScope(gateway)
        const botId = botIdOf(args)
        if (!files?.save) throw new BotTransferProblem('This device cannot save a bot file.')
        const http = httpFactory()
        const path = `/api/spaces/${encodeURIComponent(scope.spaceId)}/bots/${encodeURIComponent(botId)}/export`
        try {
            const value = await call(http, 'GET', path, undefined, 'export')
            ensureScope(gateway, scope)
            const botFile = readBotFile(value)
            const { bytes } = serializeBotFile(botFile)
            const fileName = botExportFileName(args.handle, botFile.name)
            ensureScope(gateway, scope)
            await files.save({ name: fileName, contentType: 'application/json', bytes })
            ensureScope(gateway, scope)
            return {
                fileName,
                botName: botFile.name,
                receipt: `Saved ${fileName}.`,
            }
        } catch (error) {
            throw settle(error, gateway, scope)
        }
    }

    async function previewBotImport(args: Record<string, unknown>): Promise<BotImportPreview | null> {
        const scope = openScope(gateway)
        rejectRemoteAddress(args)
        const sequence = ++reviewSeq
        staged = null
        const source = await resolveImportSource(scope, args)
        if (sequence !== reviewSeq) return null
        if (source === null) return null
        const file = validateBotFileText(source.raw)
        ensureScope(gateway, scope)
        const http = httpFactory()
        const path = `/api/spaces/${encodeURIComponent(scope.spaceId)}/bots/import/preview`
        try {
            const value = await call(http, 'POST', path, { file }, 'import')
            ensureScope(gateway, scope)
            if (sequence !== reviewSeq) return null
            const reviewId = `bot-import-${sequence}`
            const preview = readBotImportPreview(value, reviewId, source.fileName)
            staged = {
                reviewId,
                scope,
                file,
                canImport: preview.canImport,
            }
            return preview
        } catch (error) {
            throw settle(error, gateway, scope)
        }
    }

    async function importBot(args: Record<string, unknown>): Promise<Bot> {
        const scope = openScope(gateway)
        rejectRemoteAddress(args)
        if (args.confirmed !== true) {
            throw new BotTransferProblem('Review and confirm the bot before importing it.')
        }
        const reviewId = typeof args.reviewId === 'string' && args.reviewId ? args.reviewId : null
        if (!reviewId) {
            throw new BotTransferProblem('Preview the bot file before importing it.')
        }
        const current = staged
        if (!current || current.reviewId !== reviewId) {
            throw new BotTransferProblem('Preview the bot file again before importing it.')
        }
        if (!sameScope(current.scope, scope)) {
            staged = null
            throw new Error(sessionChanged)
        }
        if (args.file !== undefined) {
            if (typeof args.file !== 'string' || args.file !== current.file) {
                throw new BotTransferProblem('The bot file changed. Preview it again before importing it.')
            }
        }
        if (!current.canImport) {
            throw new BotTransferProblem(noModelMessage)
        }
        // Consume before the POST. A second tap or a lost response must not create another bot.
        staged = null
        const file = validateBotFileText(current.file)
        const http = httpFactory()
        const path = `/api/spaces/${encodeURIComponent(scope.spaceId)}/bots/import`
        try {
            const value = await call(http, 'POST', path, { file }, 'import')
            ensureScope(gateway, scope)
            const bot = readImportedBot(value)
            return bot
        } catch (error) {
            throw settle(error, gateway, scope)
        }
    }

    async function resolveImportSource(
        scope: AttachmentScope,
        args: Record<string, unknown>,
    ): Promise<{ raw: string; fileName?: string } | null> {
        if (args.source !== undefined && args.source !== 'file' && args.source !== 'text') {
            throw new BotTransferProblem("source is 'text' or 'file'.")
        }
        const hasText = args.file !== undefined && args.file !== null
        const wantsFile = args.source === 'file' || args.handle !== undefined
        if (hasText && wantsFile) {
            throw new BotTransferProblem('Choose either a bot file or pasted text, not both.')
        }
        if (hasText) {
            if (typeof args.file !== 'string') {
                throw new BotTransferProblem('Choose a valid DroverHand bot file.')
            }
            return { raw: args.file }
        }
        if (!wantsFile) {
            throw new BotTransferProblem('Choose a bot file or paste its text first.')
        }
        const picked = await pickBotHandle(args)
        ensureScope(gateway, scope)
        if (picked === null) return null
        if (isPickProblem(picked)) throw new BotTransferProblem(picked.problem)
        if (!isFileHandle(picked)) throw new BotTransferProblem('The bot file could not be read.')
        const bound = bindFileHandle(picked, scope, () => gateway.scope())
        const controller = new AbortController()
        const unsubscribe = gateway.onReset(() => controller.abort())
        const timer = setTimeout(() => controller.abort(), timeoutMs)
        try {
            if (!Number.isSafeInteger(bound.size) || bound.size < 0) {
                throw new BotTransferProblem('The bot file could not be read.')
            }
            if (bound.size > botFileMaxBytes) {
                throw new BotTransferProblem(oversizeFile)
            }
            const bytes = await readBoundedHandle(bound, botFileMaxBytes, controller.signal)
            ensureScope(gateway, scope)
            const raw = decodeBotFileBytes(bytes)
            const fileName = safePickedFileName(bound.name)
            return fileName ? { raw, fileName } : { raw }
        } catch (error) {
            throw settle(error, gateway, scope)
        } finally {
            clearTimeout(timer)
            unsubscribe()
            await Promise.resolve(bound.release()).catch(() => {})
        }
    }

    async function pickBotHandle(args: Record<string, unknown>): Promise<HostPickResult> {
        if (args.handle !== undefined) {
            if (!isFileHandle(args.handle)) throw new BotTransferProblem('The bot file could not be read.')
            return args.handle
        }
        if (!files?.pick) throw new BotTransferProblem('This device cannot choose a bot file.')
        const ticket = typeof args.ticket === 'number' && Number.isSafeInteger(args.ticket) ? args.ticket : undefined
        return files.pick({ ticket, purpose: 'attachment' })
    }
}

function rejectRemoteAddress(args: Record<string, unknown>) {
    if ('url' in args && args.url !== undefined && args.url !== null) {
        throw new BotTransferProblem('Import a bot from a local file or pasted text, not a web address.')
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

function settle(error: unknown, gateway: AttachmentGateway, scope: AttachmentScope): unknown {
    if (error instanceof AttachmentScopeChanged) return new Error(sessionChanged)
    try {
        ensureScope(gateway, scope)
    } catch (changed) {
        return changed
    }
    if (isAbort(error)) return new ApiError(0, 'The request ran out of time.')
    return error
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
        if (total > limit) throw new BotTransferProblem(oversizeFile)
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

async function call(
    http: ScopedHttp,
    method: string,
    path: string,
    body: unknown,
    kind: 'export' | 'import',
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        if (error instanceof ApiError) {
            if (error.status === 403) {
                throw new ApiError(
                    403,
                    kind === 'export'
                        ? 'Only owners and admins of this space can export bots.'
                        : 'Only owners and admins of this space can import bots.',
                )
            }
            if (error.status === 404) {
                throw new ApiError(
                    404,
                    kind === 'export' ? 'That bot is no longer available.' : 'That space is no longer available.',
                )
            }
        }
        throw error
    }
}
