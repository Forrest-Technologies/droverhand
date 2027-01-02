// Pilot project actions for the v1 project and file APIs. JSON reads and writes
// use the session space. Uploads use the scoped bounded file port. This module
// does not move conversations.

import {
    AttachmentScopeChanged,
    attachmentReadBytes,
    bindFileHandle,
    fileRuleBytes,
    maxAttachmentNameLength,
    sameScope,
    type ScopedFileHandle,
} from './attachmentBounds.ts'
import type { AttachmentGateway, UploadBody } from './attachmentHandlers.ts'
import { isFileHandle, isPickProblem, type HostFileOperations, type HostPickResult } from './attachmentHost.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ApiError, isAbort } from './http.ts'
import {
    ensurePictureScope,
    openPictureScope,
    readPictureJson,
    refusePicture,
    sendPicture,
    spacePicturePath,
} from './picture.ts'
import {
    ProjectProblem,
    createBodyOf,
    editBodyOf,
    projectIdOf,
    readProject,
    readProjectFile,
    readProjectFiles,
    readProjectThreads,
    readProjects,
} from './projects.ts'

export const projectActions = [
    'projects',
    'project',
    'getProject',
    'boardRepositories', 'connectBoardRepository', 'removeBoardRepository', 'confirmBoardPull',
    'enableBoardRepository',
    'projectBoard',
    'setBoardPreference',
    'configureBoard',
    'createBoardCard',
    'readBoardCard',
    'editBoardCard',
    'commentOnBoardCard',
    'unblockBoardCard',
    'reviewBoardCard',
    'createProject',
    'editProject',
    'projectFiles',
    'uploadProjectFile',
    'projectsDesk',
    'projectSettings',
    'saveProjectSettings',
    'closeProjectPreview',
    'closeProject',
    'reopenProject',
    'captures',
    'createCapture',
    'fileCapture',
    'discardCapture',
    'fileWorkFromChat',
] as const

export const projectJsonActions = [
    'projects',
    'project',
    'getProject',
    'boardRepositories', 'connectBoardRepository', 'removeBoardRepository', 'confirmBoardPull',
    'enableBoardRepository',
    'projectBoard',
    'setBoardPreference',
    'configureBoard',
    'createBoardCard',
    'readBoardCard',
    'editBoardCard',
    'commentOnBoardCard',
    'unblockBoardCard',
    'reviewBoardCard',
    'createProject',
    'editProject',
    'projectFiles',
    'projectsDesk',
    'projectSettings',
    'saveProjectSettings',
    'closeProjectPreview',
    'closeProject',
    'reopenProject',
    'captures',
    'createCapture',
    'fileCapture',
    'discardCapture',
    'fileWorkFromChat',
] as const

export async function handleProjects(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'projects') {
        return readProjects(await call(http, 'GET', projectsPath(http)))
    }
    if (action === 'getProject') {
        const projectId = projectIdOf(args)
        return readProject(await call(http, 'GET', projectsPath(http, `/${encodeURIComponent(projectId)}`)))
    }
    if (action === 'setBoardPreference')
        return call(http, 'PUT', projectsPath(http, '/board-preference'), { enabled: args.enabled })
    if (action === 'boardRepositories' || action.endsWith('BoardRepository') || action === 'confirmBoardPull') {
        const path = projectsPath(http, '/' + projectIdOf(args) + '/board/repositories')
        if (action === 'boardRepositories')
            return call(http, 'GET', path + (args.eventId ? '?eventId=' + encodeURIComponent(String(args.eventId)) : ''))
        if (action === 'connectBoardRepository') return call(http, 'POST', path, args.body)
        const source = path + '/' + encodeURIComponent(String(args.source))
        if (action === 'removeBoardRepository') return call(http, 'DELETE', source)
        if (action === 'enableBoardRepository') return call(http, 'POST', source + '/enable', args.body ?? { finishMerge: false })
        return call(http, 'POST', source + '/confirm/' + encodeURIComponent(String(args.event)))
    }
    if (action === 'projectBoard' || action === 'configureBoard' || action.endsWith('BoardCard')) {
        const path = projectsPath(http, '/' + projectIdOf(args) + '/board')
        if (action === 'projectBoard') return call(http, 'GET', path)
        if (action === 'configureBoard') return call(http, 'PUT', path, { enabled: args.enabled })
        if (action === 'createBoardCard') return call(http, 'POST', path + '/cards', args.body)
        if (typeof args.number !== 'number' || !Number.isSafeInteger(args.number) || args.number < 1)
            throw new ProjectProblem('Choose a card in this project.')
        const card = path + '/cards/' + args.number
        if (action === 'readBoardCard') return call(http, 'GET', card +
            (args.before ? '?before=' + encodeURIComponent(String(args.before)) : ''))
        if (action === 'editBoardCard') return call(http, 'PUT', card, args.body)
        if (action === 'commentOnBoardCard') return call(http, 'POST', card + '/comments', args.body)
        if (action === 'unblockBoardCard') return call(http, 'POST', card + '/unblock', args.body)
        if (action === 'reviewBoardCard') return call(http, 'POST', card + '/review', args.body)
    }
    if (action === 'projectsDesk') return call(http, 'GET', projectsPath(http, '/desk'))
    if (action === 'projectSettings') return call(http, 'GET', projectsPath(http, '/settings'))
    if (action === 'saveProjectSettings') return call(http, 'PUT', projectsPath(http, '/settings'), args.body)
    if (action === 'closeProjectPreview')
        return call(http, 'GET', projectsPath(http, `/${encodeURIComponent(projectIdOf(args))}/close-preview`))
    if (action === 'closeProject')
        return call(http, 'POST', projectsPath(http, `/${encodeURIComponent(projectIdOf(args))}/close`), args.body ?? { cancelRuns: false })
    if (action === 'reopenProject')
        return call(http, 'POST', projectsPath(http, `/${encodeURIComponent(projectIdOf(args))}/reopen`))
    if (action === 'captures') return call(http, 'GET', `/api/spaces/${encodeURIComponent(http.spaceId)}/captures`)
    if (action === 'createCapture') return call(http, 'POST', `/api/spaces/${encodeURIComponent(http.spaceId)}/captures`, args.body)
    if (action === 'fileCapture' || action === 'discardCapture') {
        const capture = typeof args.capture === 'string' ? args.capture : ''
        if (!capture) throw new ProjectProblem('Choose a capture.')
        const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/captures/${encodeURIComponent(capture)}`
        return call(http, 'POST', path + (action === 'fileCapture' ? '/file' : '/discard'), action === 'fileCapture' ? args.body : undefined)
    }
    if (action === 'fileWorkFromChat') {
        const thread = typeof args.thread === 'string' ? args.thread : ''
        if (!thread) throw new ProjectProblem('Choose a chat.')
        return call(http, 'POST', `/api/spaces/${encodeURIComponent(http.spaceId)}/threads/${encodeURIComponent(thread)}/file-work`, args.body)
    }
    if (action === 'project') {
        const projectId = projectIdOf(args)
        return readProjectThreads(
            await call(http, 'GET', projectsPath(http, `/${encodeURIComponent(projectId)}/threads`)),
            projectId,
        )
    }
    if (action === 'createProject') {
        return readProject(await call(http, 'POST', projectsPath(http), createBodyOf(args)))
    }
    if (action === 'editProject') {
        const projectId = projectIdOf(args)
        return readProject(await call(http, 'PUT', projectsPath(http, `/${encodeURIComponent(projectId)}`), editBodyOf(args)))
    }
    if (action === 'projectFiles') {
        const projectId = projectIdOf(args)
        return readProjectFiles(
            await call(http, 'GET', projectsPath(http, `/${encodeURIComponent(projectId)}/files`)),
            projectId,
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

export function createProjectFileHandlers(gateway: AttachmentGateway, files: HostFileOperations | undefined) {
    const calls = new Set<AbortController>()
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const stop = gateway.onReset(() => {
        for (const controller of calls) controller.abort(cancelled())
    })

    return {
        dispose() {
            stop()
            for (const controller of calls) controller.abort(cancelled())
        },
        async upload(args: Record<string, unknown> = {}) {
            const scope = openPictureScope(gateway, args)
            const projectId = projectIdOf(args)
            const picked = await resolveProjectHandle(files, args)
            ensurePictureScope(gateway, scope)
            if (picked == null) return null
            if (isPickProblem(picked)) throw new Error(picked.problem)
            if (!isFileHandle(picked)) throw new Error('The file could not be read.')
            const bound = bindFileHandle(picked, scope, () => gateway.scope())
            const controller = new AbortController()
            calls.add(controller)
            const gate = link(controller, timeoutMs)
            try {
                const limit = await loadFileLimit(gateway, scope, gate.signal)
                const refusal = localProjectFileRefusal(bound, limit)
                if (refusal) throw new Error(refusal)
                const name = bound.name.trim()
                const payload =
                    bound.size > 0
                        ? await sendKnown(gateway, scope, projectId, name, bound, gate.signal)
                        : await sendMeasured(gateway, scope, projectId, name, bound, limit, gate.signal)
                ensurePictureScope(gateway, scope)
                if (!payload.completed) throw new Error('The file was not sent.')
                return payload.entry
            } catch (error) {
                throw settle(error, gateway, scope, gate.timedOut())
            } finally {
                gate.clear()
                calls.delete(controller)
                await Promise.resolve(bound.release()).catch(() => {})
            }
        },
    }
}

async function resolveProjectHandle(
    files: HostFileOperations | undefined,
    args: Record<string, unknown>,
): Promise<HostPickResult> {
    if (isFileHandle(args.handle)) return args.handle
    if (!files?.pick) throw new Error('Choose a file first.')
    const ticket = typeof args.ticket === 'number' && Number.isSafeInteger(args.ticket) ? args.ticket : undefined
    return files.pick({ ticket, purpose: 'project' })
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            if (result.value && typeof result.value === 'object' &&
                'title' in result.value && typeof result.value.title === 'string')
                throw new ProjectProblem(
                    result.value.title,
                    result.status,
                    'code' in result.value && typeof result.value.code === 'string' ? result.value.code : '',
                )
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

function projectsPath(http: ScopedHttp, rest = ''): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/projects${rest}`
}

async function loadFileLimit(
    gateway: AttachmentGateway,
    scope: NonNullable<ReturnType<AttachmentGateway['scope']>>,
    signal: AbortSignal,
): Promise<number> {
    const response = await sendPicture(
        gateway,
        scope,
        'GET',
        spacePicturePath(scope, '/files/rules'),
        undefined,
        signal,
        'application/json',
    )
    if (!response.ok) throw await refusePicture(response)
    const limit = fileRuleBytes(await readPictureJson(response))
    ensurePictureScope(gateway, scope)
    return limit
}

function localProjectFileRefusal(handle: ScopedFileHandle, maxFileBytes: number): string | null {
    const name = handle.name.trim()
    if (!name || name.length > maxAttachmentNameLength || /[\0\r\n]/.test(name)) return 'This file name cannot be sent.'
    if (!Number.isSafeInteger(handle.size) || handle.size < 0) return 'The file could not be read.'
    if (handle.size > maxFileBytes) {
        return `This file is larger than the most this server takes.`
    }
    return null
}

async function sendKnown(
    gateway: AttachmentGateway,
    scope: NonNullable<ReturnType<AttachmentGateway['scope']>>,
    projectId: string,
    name: string,
    handle: ScopedFileHandle,
    signal: AbortSignal,
) {
    const body = puller(handle.read(signal), handle.size, signal, () => ensurePictureScope(gateway, scope))
    return postProjectFile(gateway, scope, projectId, name, body, signal)
}

async function sendMeasured(
    gateway: AttachmentGateway,
    scope: NonNullable<ReturnType<AttachmentGateway['scope']>>,
    projectId: string,
    name: string,
    handle: ScopedFileHandle,
    maxFileBytes: number,
    signal: AbortSignal,
) {
    const measured = await measure(handle.read(signal), maxFileBytes, signal, () => ensurePictureScope(gateway, scope))
    const body = puller(once(measured, signal), measured.byteLength, signal, () => ensurePictureScope(gateway, scope))
    return postProjectFile(gateway, scope, projectId, name, body, signal)
}

async function postProjectFile(
    gateway: AttachmentGateway,
    scope: NonNullable<ReturnType<AttachmentGateway['scope']>>,
    projectId: string,
    name: string,
    body: UploadBody & { completed: boolean },
    signal: AbortSignal,
) {
    const path = spacePicturePath(
        scope,
        `/projects/${encodeURIComponent(projectId)}/files?name=${encodeURIComponent(name)}`,
    )
    const response = await sendPicture(gateway, scope, 'POST', path, body, signal, 'application/json')
    if (response.status === 404) throw new ApiError(404, 'That project is not available.')
    if (response.status !== 201) {
        if (!response.ok) throw await refusePicture(response)
        throw new Error('The server’s answer could not be read.')
    }
    return { entry: readProjectFile(await readPictureJson(response), projectId), completed: body.completed }
}

async function measure(
    source: AsyncIterable<Uint8Array>,
    maxFileBytes: number,
    signal: AbortSignal,
    ensureLive: () => void,
): Promise<Uint8Array> {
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
            if (size > maxFileBytes) throw new Error('This file is larger than the most this server takes.')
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
    return bytes
}

function puller(
    source: AsyncIterable<Uint8Array>,
    expected: number,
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

function settle(
    error: unknown,
    gateway: AttachmentGateway,
    scope: NonNullable<ReturnType<AttachmentGateway['scope']>>,
    timedOut: boolean,
): Error {
    if (!(error instanceof AttachmentScopeChanged)) {
        const current = gateway.scope()
        if (!current || !sameScope(current, scope)) return new AttachmentScopeChanged()
    }
    if (error instanceof AttachmentScopeChanged) return error
    if (error instanceof ProjectProblem) return error
    if (isAbort(error)) {
        if (timedOut) return new ApiError(0, 'The request ran out of time.')
        return new Error('The upload was cancelled.')
    }
    if (error instanceof Error) return error
    return new Error('Couldn’t connect. Try again.')
}

function cancelled(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}

function link(caller: AbortController, timeoutMs: number): { signal: AbortSignal; timedOut: () => boolean; clear: () => void } {
    const linked = new AbortController()
    let expired = false
    const timer = setTimeout(() => {
        expired = true
        const error = new Error('The request ran out of time.')
        error.name = 'AbortError'
        linked.abort(error)
    }, timeoutMs)
    const onCaller = () => linked.abort(caller.signal.reason)
    if (caller.signal.aborted) linked.abort(caller.signal.reason)
    else caller.signal.addEventListener('abort', onCaller)
    return {
        signal: linked.signal,
        timedOut: () => expired,
        clear() {
            clearTimeout(timer)
            caller.signal.removeEventListener('abort', onCaller)
        },
    }
}
