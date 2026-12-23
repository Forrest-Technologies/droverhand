// Chat attachment operations for the v1 file API. Wire them from the shared
// transport; this module does not register itself. See client/attachments.md.

import type { HostFileOperations } from './attachmentHost.ts'
import { projectIdOf } from './projects.ts'
import {
    boundDownloadLimit, contentLengthOf, dispositionOf, mediaTypeOf, resolveSavedFileName,
} from './projectRemoval.ts'
import { decodeUtf8 } from './speech.ts'
import type { Params, Signal } from './client.ts'
import { ApiError, isAbort } from './http.ts'
import { apiUrl, parseOrigin } from './origin.ts'
import {
    AttachmentScopeChanged,
    attachmentReadBytes,
    attachmentRules,
    bindFileHandle,
    chatPreview,
    fileRuleBytes,
    isUuid,
    isolatedPreview,
    localAttachmentRefusal,
    oversizeProblem,
    sameScope,
    storedAttachment,
    type NativePreview,
    type AttachmentRules,
    type AttachmentScope,
    type ScopedFileHandle,
    type StoredAttachment,
} from './attachmentBounds.ts'

export type {
    AttachmentRules,
    AttachmentScope,
    ScopedFileHandle,
    StoredAttachment,
} from './attachmentBounds.ts'

export const chatAttachmentActions = ['attach', 'detach', 'preview', 'saveAttachment', 'openHtmlPreview'] as const

export type AttachmentAuthorization = {
    bearer: string | null
    cookie: string | null
    antiforgery: string | null
    credentials: 'include' | 'omit'
}

/** Bytes the adapter must pull, in order, while it writes the socket. */
export type UploadBody = {
    length: number
    next(signal: AbortSignal): Promise<Uint8Array | null>
}

export type AttachmentFetchResponse = {
    ok: boolean
    status: number
    type: string
    headers: { get(name: string): string | null }
    text(): Promise<string>
    bytes(limit: number, signal: AbortSignal): Promise<Uint8Array>
}

export type AttachmentFetch = (
    url: string,
    init: {
        method: string
        headers: Headers
        body?: string | UploadBody
        redirect: 'manual'
        credentials: 'include' | 'omit'
        signal: AbortSignal
    },
) => Promise<AttachmentFetchResponse>

/**
 * What the session owner supplies. `authorize` must mint headers for the given
 * scope's origin, or return null when that origin's credentials are gone.
 * It must not substitute a newer origin's token.
 */
export type AttachmentGateway = {
    scope(): AttachmentScope | null
    onReset(listener: () => void): () => void
    authorize(scope: AttachmentScope, method: string): Promise<AttachmentAuthorization | null>
    fetch: AttachmentFetch
    timeoutMs?: number
}

export type DownloadedAttachment = {
    fileId: string
    name: string | null
    contentType: string
    disposition: 'attachment' | 'inline'
    bytes: Uint8Array
}

export type HtmlPreview = { address: string; grant: string } | { problem: string }

type SoftRefusal = { problem: string; refusal?: string }

export type IsolatedPreview = { address: string; close(): void } | { problem: string }

export function createAttachmentHandlers(gateway: AttachmentGateway, files?: HostFileOperations, browser = false) {
    const calls = new Set<AbortController>()
    const uploads = new Map<string, AbortController>()
    const unsubscribe = gateway.onReset(() => {
        for (const controller of calls) controller.abort(cancelled())
    })
    const timeoutMs = gateway.timeoutMs ?? 100_000

    function begin(localId?: string): AbortController {
        const controller = new AbortController()
        calls.add(controller)
        if (localId) uploads.set(localId, controller)
        return controller
    }

    function end(controller: AbortController, localId?: string) {
        calls.delete(controller)
        if (localId) uploads.delete(localId)
    }

    return {
        actions: chatAttachmentActions,
        knows(action: string): boolean {
            return (chatAttachmentActions as readonly string[]).includes(action)
        },
        handle(action: string, args: Params = {}, onEvent?: (event: Signal) => void): Promise<unknown> {
            if (action === 'attach') return attach(args, onEvent)
            if (action === 'detach') return detach(args)
            if (action === 'preview') return preview(args)
            if (action === 'saveAttachment') return saveAttachment(args, onEvent)
            if (action === 'openHtmlPreview') return openHtmlPreview(args)
            return Promise.reject(new Error(`The shared client has no HTTP mapping for '${action}' yet.`))
        },
        download(args: Params = {}): Promise<DownloadedAttachment> {
            return download(args)
        },
        mintHtmlPreview(args: Params = {}): Promise<HtmlPreview> {
            return mintHtmlPreview(args)
        },
        revokeHtmlPreview(args: Params = {}): Promise<void> {
            return revokeHtmlPreview(args)
        },
        cancel(localId?: string) {
            if (localId === undefined) {
                for (const controller of calls) controller.abort(cancelled())
                return
            }
            uploads.get(localId)?.abort(cancelled())
        },
        dispose() {
            unsubscribe()
            for (const controller of calls) controller.abort(cancelled())
        },
    }

    async function attach(args: Params, onEvent?: (event: Signal) => void): Promise<unknown> {
        const raw = isHandle(args.handle) ? args.handle : null
        let close = async () => {
            if (raw) await Promise.resolve(raw.release()).catch(() => {})
        }
        try {
            const scope = openScope(gateway, args)
            if (args.handle == null) throw new Error('Choose a file first.')
            if (!raw) throw new Error('The file could not be read.')
            const bound = bindFileHandle(raw, scope, () => gateway.scope())
            close = async () => {
                await Promise.resolve(bound.release()).catch(() => {})
            }
            const controller = begin(bound.localId)
            const gate = link(controller, timeoutMs)
            let storedId: string | undefined
            try {
                const thread = threadOf(args)
                const count = countOf(args)
                const rules = await loadRules(scope, thread, args.rules, gate.signal)
                const refusal = localAttachmentRefusal({
                    name: bound.name,
                    size: bound.size,
                    count,
                    contentType: bound.contentType,
                    width: bound.width,
                    height: bound.height,
                    rules,
                })
                if (refusal) return refusal
                const name = bound.name.trim()
                const payload =
                    bound.size > 0
                        ? await sendKnown(scope, thread, name, bound, gate.signal, onEvent)
                        : await sendMeasured(scope, thread, name, bound, rules, gate.signal, onEvent)
                if ('problem' in payload) return payload
                storedId = payload.file.id
                ensure(gateway, scope)
                if (!payload.completed) throw new Error('The file was not sent.')
                ensure(gateway, scope)
                storedId = undefined
                return payload.file
            } catch (error) {
                if (storedId) await removeQuietly(scope, storedId)
                throw settle(error, gateway, scope, gate.timedOut())
            } finally {
                gate.clear()
                end(controller, bound.localId)
            }
        } finally {
            await close()
        }
    }

    async function detach(args: Params): Promise<void> {
        const scope = openScope(gateway, args)
        const file = fileOf(args)
        const controller = begin()
        const gate = link(controller, timeoutMs)
        try {
            await deleteFile(scope, file, gate.signal)
        } catch (error) {
            throw settle(error, gateway, scope, gate.timedOut())
        } finally {
            gate.clear()
            end(controller)
        }
    }

    async function openHtmlPreview(args: Params): Promise<IsolatedPreview> {
        if (!browser) throw new Error('This device cannot preview HTML safely.')
        const scope = openScope(gateway, args)
        const file = fileOf(args)
        const result = await mintHtmlPreview(args)
        if ('problem' in result) return { problem: 'HTML preview is unavailable.' }
        ensure(gateway, scope)
        return { address: result.address, close: () => void revokeQuietly(scope, file, result.grant) }
    }

    async function saveAttachment(args: Params, onEvent?: (event: Signal) => void) {
        if (!files?.save || args.project) throw new Error('This device cannot save chat files.')
        const scope = openScope(gateway, args)
        const { name, bytes, contentType } = await download(args)
        ensure(gateway, scope)
        if ((args.signal as AbortSignal | undefined)?.aborted) throw cancelled()
        onEvent?.({ kind: 'saving' })
        const saved = await files.save({ name, bytes, contentType })
        ensure(gateway, scope)
        if (saved === false) return null
        return { fileId: args.file }
    }

    async function preview(args: Params): Promise<NativePreview> {
        // Native preview is authorized by file id for both project members and chat participants.
        if (args.project !== undefined) projectIdOf(args)
        const scope = openScope(gateway, args)
        const file = fileOf(args)
        const controller = begin()
        const gate = link(controller, timeoutMs, args.signal as AbortSignal | undefined)
        try {
            const response = await send(
                gateway,
                scope,
                'GET',
                `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/${encodeURIComponent(file)}/native-preview`,
                undefined,
                gate.signal,
                'application/json',
            )
            if (response.status === 404) throw new ApiError(404, 'That file is not available.')
            if (!response.ok) throw await refused(response)
            // Ten base64-encoded 1 MiB page images plus the worker's bounded text.
            const bytes = await response.bytes(14 * 1024 * 1024, gate.signal)
            ensure(gateway, scope)
            const raw = decodeUtf8(bytes, () => new Error('The preview could not be read.'))
            return chatPreview(JSON.parse(raw))
        } catch (error) {
            throw settle(error, gateway, scope, gate.timedOut())
        } finally {
            gate.clear()
            end(controller)
        }
    }

    async function download(args: Params): Promise<DownloadedAttachment> {
        const scope = openScope(gateway, args)
        const file = fileOf(args)
        const controller = begin()
        const gate = link(controller, timeoutMs, args.signal as AbortSignal | undefined)
        try {
            const rules = await send(
                gateway,
                scope,
                'GET',
                `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/rules`,
                undefined,
                gate.signal,
                'application/json',
            )
            if (!rules.ok) throw await refused(rules)
            const maxFileBytes = boundDownloadLimit(fileRuleBytes(await readJson(rules)))
            ensure(gateway, scope)
            const response = await send(
                gateway,
                scope,
                'GET',
                `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/${encodeURIComponent(file)}?download=true`,
                undefined,
                gate.signal,
                '*/*',
            )
            if (response.status === 404) throw new ApiError(404, 'That file is not available.')
            if (!response.ok) throw await refused(response)
            if (response.status !== 200) throw new Error('The file could not be read.')
            const declared = contentLengthOf(response.headers.get('content-length'))
            if (declared !== null && declared > maxFileBytes) throw new ApiError(413, oversizeProblem(maxFileBytes).problem, 'too_large')
            const type = mediaTypeOf(response.headers.get('content-type') ?? 'application/octet-stream')
            const disposition = dispositionOf(response.headers.get('content-disposition'))
            if (type === 'text/html' && disposition !== 'attachment') {
                throw new Error('This file cannot be shown on this server.')
            }
            const limit = typeof args.maxBytes === 'number' ? Math.min(maxFileBytes, args.maxBytes) : maxFileBytes
            if (!Number.isSafeInteger(limit) || limit <= 0 || response.status !== 200) {
                throw new Error('The file could not be read.')
            }
            if (declared !== null && declared > limit) throw new ApiError(413, oversizeProblem(limit).problem, 'too_large')
            let bytes: Uint8Array
            try {
                bytes = await response.bytes(limit, gate.signal)
            } catch (error) {
                if (error instanceof Error && /larger than the limit/.test(error.message)) {
                    throw new ApiError(413, oversizeProblem(limit).problem, 'too_large')
                }
                throw error
            }
            if (bytes.byteLength > limit) throw new ApiError(413, oversizeProblem(limit).problem, 'too_large')
            ensure(gateway, scope)
            return {
                fileId: file,
                name: resolveSavedFileName(
                    response.headers.get('content-disposition'),
                    typeof args.name === 'string' ? args.name : null,
                ),
                contentType: type,
                disposition,
                bytes,
            }
        } catch (error) {
            throw settle(error, gateway, scope, gate.timedOut())
        } finally {
            gate.clear()
            end(controller)
        }
    }

    async function mintHtmlPreview(args: Params): Promise<HtmlPreview> {
        const scope = openScope(gateway, args)
        const file = fileOf(args)
        const controller = begin()
        const gate = link(controller, timeoutMs)
        try {
            const response = await send(
                gateway,
                scope,
                'POST',
                `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/${encodeURIComponent(file)}/preview`,
                undefined,
                gate.signal,
                'application/json',
            )
            if (response.status === 404) throw new ApiError(404, 'That file is not available.')
            if (!response.ok) throw await refused(response)
            const payload = record(await readJson(response))
            const problem = typeof payload.problem === 'string' ? payload.problem : ''
            const grant = typeof payload.grant === 'string' ? payload.grant : ''
            const address = typeof payload.address === 'string' ? payload.address : ''
            ensure(gateway, scope)
            if (address && isolatedPreview(scope.origin, address, grant)) {
                return { address, grant }
            }
            if (/^[0-9a-f]{64}$/.test(grant)) await revokeQuietly(scope, file, grant)
            return { problem: problem || 'DroverHand could not preview this file. Download is still available.' }
        } catch (error) {
            throw settle(error, gateway, scope, gate.timedOut())
        } finally {
            gate.clear()
            end(controller)
        }
    }

    async function revokeHtmlPreview(args: Params): Promise<void> {
        const scope = openScope(gateway, args)
        const file = fileOf(args)
        const grant = args.grant
        if (typeof grant !== 'string' || !/^[0-9a-f]{64}$/.test(grant)) {
            throw new Error('DroverHand could not close that preview.')
        }
        const controller = begin()
        const gate = link(controller, timeoutMs)
        try {
            await revoke(scope, file, grant, gate.signal)
        } catch (error) {
            throw settle(error, gateway, scope, gate.timedOut())
        } finally {
            gate.clear()
            end(controller)
        }
    }

    async function loadRules(scope: AttachmentScope, thread: string, supplied: unknown, signal: AbortSignal): Promise<AttachmentRules> {
        if (supplied !== undefined) {
            ensure(gateway, scope)
            return attachmentRules(supplied)
        }
        const response = await send(
            gateway,
            scope,
            'GET',
            `/api/spaces/${encodeURIComponent(scope.spaceId)}/threads/${encodeURIComponent(thread)}/attachment-rules`,
            undefined,
            signal,
            'application/json',
        )
        if (response.status === 404) throw new ApiError(404, 'That conversation is not available.')
        if (!response.ok) throw await refused(response)
        const rules = attachmentRules(await readJson(response))
        ensure(gateway, scope)
        return rules
    }

    async function sendKnown(
        scope: AttachmentScope,
        thread: string,
        name: string,
        handle: ScopedFileHandle,
        signal: AbortSignal,
        onEvent?: (event: Signal) => void,
    ): Promise<{ file: StoredAttachment; completed: boolean } | SoftRefusal> {
        const body = puller(handle.read(signal), handle.size, (sent) => progress(onEvent, sent, handle.size), signal, () =>
            ensure(gateway, scope),
        )
        return postFile(scope, thread, name, body, signal)
    }

    async function sendMeasured(
        scope: AttachmentScope,
        thread: string,
        name: string,
        handle: ScopedFileHandle,
        rules: AttachmentRules,
        signal: AbortSignal,
        onEvent?: (event: Signal) => void,
    ): Promise<{ file: StoredAttachment; completed: boolean } | SoftRefusal> {
        const measured = await measure(handle.read(signal), rules.maxFileBytes, signal, () => ensure(gateway, scope))
        if ('problem' in measured) return measured
        const body = puller(
            once(measured.bytes, signal),
            measured.bytes.byteLength,
            (sent) => progress(onEvent, sent, measured.bytes.byteLength),
            signal,
            () => ensure(gateway, scope),
        )
        return postFile(scope, thread, name, body, signal)
    }

    async function postFile(
        scope: AttachmentScope,
        thread: string,
        name: string,
        body: UploadBody & { completed: boolean },
        signal: AbortSignal,
    ): Promise<{ file: StoredAttachment; completed: boolean } | SoftRefusal> {
        const path = `/api/spaces/${encodeURIComponent(scope.spaceId)}/threads/${encodeURIComponent(thread)}/files?name=${encodeURIComponent(name)}`
        const response = await send(gateway, scope, 'POST', path, body, signal, 'application/json')
        if (response.status === 404) throw new ApiError(404, 'That conversation is not available.')
        if (response.status !== 201) {
            if (!response.ok) {
                const error = await refused(response)
                const soft = softRefusal(error)
                if (soft) return soft
                throw error
            }
            throw new Error('The server’s answer could not be read.')
        }
        return { file: storedAttachment(await readJson(response)), completed: body.completed }
    }

    async function deleteFile(scope: AttachmentScope, file: string, signal: AbortSignal, stale = false) {
        const response = await send(
            gateway,
            scope,
            'DELETE',
            `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/${encodeURIComponent(file)}`,
            undefined,
            signal,
            'application/json',
            stale,
        )
        if (response.status === 204) return
        if (response.status === 404) throw new ApiError(404, 'That file is not available.')
        throw await refused(response)
    }

    async function removeQuietly(scope: AttachmentScope, file: string) {
        const controller = begin()
        const gate = link(controller, timeoutMs)
        try {
            await deleteFile(scope, file, gate.signal, true)
        } catch {
            // The server sweeps an unsent upload that this cleanup could not reach.
        } finally {
            gate.clear()
            end(controller)
        }
    }

    async function revoke(scope: AttachmentScope, file: string, grant: string, signal: AbortSignal, stale = false) {
        const response = await send(
            gateway,
            scope,
            'POST',
            `/api/spaces/${encodeURIComponent(scope.spaceId)}/files/${encodeURIComponent(file)}/preview/revoke`,
            JSON.stringify({ grant }),
            signal,
            'application/json',
            stale,
        )
        if (response.status !== 204 && !response.ok) throw await refused(response)
    }

    async function revokeQuietly(scope: AttachmentScope, file: string, grant: string) {
        try {
            const controller = begin()
            const gate = link(controller, timeoutMs)
            try {
                await revoke(scope, file, grant, gate.signal, true)
            } finally {
                gate.clear()
                end(controller)
            }
        } catch {
            // A grant that cannot be closed expires on its own.
        }
    }
}

function openScope(gateway: AttachmentGateway, args: Params): AttachmentScope {
    const scope = gateway.scope()
    if (!scope || !scope.userId || !scope.email || !Number.isSafeInteger(scope.generation) || scope.generation < 0) {
        throw new Error('Choose an account and a space first.')
    }
    if (!isUuid(scope.spaceId)) throw new Error('This request belongs to another space.')
    const origin = parseOrigin(scope.origin)
    if (origin !== scope.origin) throw new Error('The server address is only the origin.')
    if (typeof args.account === 'string' && args.account !== scope.email && args.account !== scope.userId) {
        throw new Error('This request belongs to another account.')
    }
    if (args.account !== undefined && typeof args.account !== 'string') throw new Error('Choose an account and a space first.')
    if (typeof args.space === 'string' && args.space !== scope.spaceId) throw new Error('This request belongs to another space.')
    if (args.space !== undefined && typeof args.space !== 'string') throw new Error('Choose an account and a space first.')
    return scope
}

function ensure(gateway: AttachmentGateway, scope: AttachmentScope) {
    const current = gateway.scope()
    if (!current || !sameScope(current, scope)) throw new AttachmentScopeChanged()
}

function settle(error: unknown, gateway: AttachmentGateway, scope: AttachmentScope, timedOut: boolean): Error {
    if (!(error instanceof AttachmentScopeChanged)) {
        const current = gateway.scope()
        if (!current || !sameScope(current, scope)) return new AttachmentScopeChanged()
    }
    if (error instanceof AttachmentScopeChanged) return error
    if (isAbort(error)) {
        if (timedOut) return new ApiError(0, 'The request ran out of time.')
        return new Error('The upload was cancelled.')
    }
    if (error instanceof Error) return error
    return new Error('Couldn’t connect. Try again.')
}

function threadOf(args: Params): string {
    const thread = args.thread
    if (typeof thread !== 'string' || !isUuid(thread)) throw new Error('Choose a conversation first.')
    return thread
}

function fileOf(args: Params): string {
    const file = args.file
    if (typeof file !== 'string' || !isUuid(file)) throw new Error('Choose a file first.')
    return file
}

function countOf(args: Params): number {
    if (typeof args.count !== 'number' || !Number.isSafeInteger(args.count) || args.count < 0) {
        throw new Error('The saved attachment list could not be read.')
    }
    return args.count
}

function isHandle(value: unknown): value is ScopedFileHandle {
    if (!value || typeof value !== 'object') return false
    const handle = value as ScopedFileHandle
    return (
        typeof handle.localId === 'string' &&
        handle.localId.length > 0 &&
        typeof handle.name === 'string' &&
        typeof handle.size === 'number' &&
        typeof handle.read === 'function' &&
        typeof handle.release === 'function'
    )
}

function progress(onEvent: ((event: Signal) => void) | undefined, sent: number, total: number) {
    if (sent > 0 && total > 0) onEvent?.({ kind: 'upload', sent, total })
}

async function measure(
    source: AsyncIterable<Uint8Array>,
    maxFileBytes: number,
    signal: AbortSignal,
    ensureLive: () => void,
): Promise<{ bytes: Uint8Array } | SoftRefusal> {
    const iterator = source[Symbol.asyncIterator]()
    const parts: Uint8Array[] = []
    let size = 0
    try {
        while (true) {
            ensureLive()
            if (signal.aborted) throw cancelled()
            const step = await iterator.next()
            if (step.done) break
            if (!(step.value instanceof Uint8Array)) throw new Error('The file could not be read.')
            size += step.value.byteLength
            if (size > maxFileBytes) return oversizeProblem(maxFileBytes)
            parts.push(step.value.slice())
        }
    } finally {
        await iterator.return?.().catch(() => {})
    }
    const bytes = new Uint8Array(size)
    let offset = 0
    for (const part of parts) {
        bytes.set(part, offset)
        offset += part.byteLength
    }
    return { bytes }
}

function puller(
    source: AsyncIterable<Uint8Array>,
    expected: number,
    onProgress: (sent: number) => void,
    signal: AbortSignal,
    ensureLive: () => void,
): UploadBody & { completed: boolean } {
    const iterator = source[Symbol.asyncIterator]()
    const queue: Uint8Array[] = []
    let sent = 0
    let reading = true
    let completed = false
    return {
        length: expected,
        get completed() {
            return completed
        },
        async next(current: AbortSignal): Promise<Uint8Array | null> {
            try {
                ensureLive()
                if (current.aborted || signal.aborted) throw cancelled()
                while (queue.length === 0 && reading) {
                    const step = await iterator.next()
                    if (step.done) {
                        reading = false
                        break
                    }
                    if (!(step.value instanceof Uint8Array)) throw new Error('The file could not be read.')
                    for (const piece of pieces(step.value)) queue.push(piece)
                }
                const piece = queue.shift()
                if (!piece) {
                    if (sent !== expected) throw new Error('The file could not be read.')
                    completed = true
                    await iterator.return?.().catch(() => {})
                    return null
                }
                sent += piece.byteLength
                if (sent > expected) throw new Error('The file is larger than the server takes.')
                onProgress(sent)
                return piece
            } catch (error) {
                await iterator.return?.().catch(() => {})
                throw error
            }
        },
    }
}

async function* once(bytes: Uint8Array, signal: AbortSignal): AsyncIterable<Uint8Array> {
    if (signal.aborted) throw cancelled()
    if (bytes.byteLength > 0) yield bytes
}

function pieces(chunk: Uint8Array): Uint8Array[] {
    if (chunk.byteLength === 0) return []
    const parts: Uint8Array[] = []
    for (let offset = 0; offset < chunk.byteLength; offset += attachmentReadBytes) {
        parts.push(chunk.slice(offset, offset + attachmentReadBytes))
    }
    return parts
}

async function send(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    method: string,
    path: string,
    body: string | UploadBody | undefined,
    signal: AbortSignal,
    accept: string,
    stale = false,
): Promise<AttachmentFetchResponse> {
    // Cleanup of a file already stored may run after the person has changed server or
    // space. It still speaks only to the scope that stored the file.
    if (signal.aborted) throw cancelled()
    if (!stale) ensure(gateway, scope)
    const auth = await gateway.authorize(scope, method)
    if (!stale) ensure(gateway, scope)
    if (signal.aborted) throw cancelled()
    if (!auth) throw new Error('Sign in before continuing.')
    if (auth.credentials !== 'include' && auth.credentials !== 'omit') throw new Error('The request could not be sent.')
    const headers = new Headers()
    headers.set('Accept', accept)
    if (typeof body === 'string') headers.set('Content-Type', 'application/json')
    else if (body) headers.set('Content-Type', 'application/octet-stream')
    if (auth.bearer) {
        safeHeader(auth.bearer)
        headers.set('Authorization', `Bearer ${auth.bearer}`)
    } else if (method !== 'GET' && method !== 'HEAD') {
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
            gateway.fetch(url, { method, headers, body, redirect: 'manual', credentials: auth.credentials, signal }),
        )
        if (response.type === 'opaqueredirect' || response.status === 0 || (response.status >= 300 && response.status < 400)) {
            throw new ApiError(0, 'The server redirected the request.')
        }
        return response
    } catch (error) {
        if (isAbort(error) || error instanceof ApiError || error instanceof AttachmentScopeChanged) throw error
        if (error instanceof TypeError) throw new Error('Couldn’t connect. Try again.')
        if (error instanceof Error) throw error
        throw new Error('Couldn’t connect. Try again.')
    }
}

function observe<T>(signal: AbortSignal, work: Promise<T>): Promise<T> {
    if (signal.aborted) return Promise.reject(abortReason(signal))
    return new Promise((resolve, reject) => {
        const onAbort = () => reject(abortReason(signal))
        signal.addEventListener('abort', onAbort, { once: true })
        work.then(resolve, reject).finally(() => signal.removeEventListener('abort', onAbort))
    })
}

async function readJson(response: AttachmentFetchResponse): Promise<unknown> {
    const text = await response.text()
    if (text.length > 1024 * 1024) throw new Error('The server’s answer could not be read.')
    if (!text) return undefined
    try {
        return JSON.parse(text) as unknown
    } catch {
        throw new Error('The server’s answer could not be read.')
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
    const recordValue = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
    const title =
        typeof recordValue.title === 'string' && recordValue.title
            ? recordValue.title
            : `The server refused the request (${response.status}).`
    const reason = typeof recordValue.refusal === 'string' ? recordValue.refusal : undefined
    return new ApiError(response.status, title, reason)
}

function softRefusal(error: ApiError): SoftRefusal | null {
    if (error.status !== 413 && error.status !== 422 && error.status !== 503) return null
    return error.refusal ? { problem: error.message, refusal: error.refusal } : { problem: error.message }
}

function record(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The server’s answer could not be read.')
    return value as Record<string, unknown>
}

function safeHeader(value: string) {
    if (/[\r\n]/.test(value)) throw new Error('The request could not be sent.')
}

function cancelled(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}

function abortReason(signal: AbortSignal): Error {
    if (signal.reason instanceof Error && signal.reason.name === 'AbortError') return signal.reason
    return cancelled()
}

function link(caller: AbortController, timeoutMs: number, external?: AbortSignal): { signal: AbortSignal; timedOut: () => boolean; clear: () => void } {
    const linked = new AbortController()
    let expired = false
    const timer = setTimeout(() => {
        expired = true
        const error = new Error('The request ran out of time.')
        error.name = 'AbortError'
        linked.abort(error)
    }, timeoutMs)
    const stop = () => caller.abort(cancelled())
    if (external?.aborted) stop()
    else external?.addEventListener('abort', stop, { once: true })
    const onCaller = () => linked.abort(caller.signal.reason)
    if (caller.signal.aborted) linked.abort(caller.signal.reason)
    else caller.signal.addEventListener('abort', onCaller)
    return {
        signal: linked.signal,
        timedOut: () => expired,
        clear() {
            clearTimeout(timer)
            external?.removeEventListener('abort', stop)
            caller.signal.removeEventListener('abort', onCaller)
        },
    }
}
