// Stages a bot portrait from a scoped host pick, then uploads it on save.
// Crew keeps the preview URI; the definition write receives the stored file id.

import {
    AttachmentScopeChanged,
    attachmentReadBytes,
    bindFileHandle,
    fileRuleBytes,
    isUuid,
    sameScope,
    type AttachmentScope,
    type ScopedFileHandle,
} from './attachmentBounds.ts'
import type { AttachmentGateway, UploadBody } from './attachmentHandlers.ts'
import { isFileHandle, isPickProblem, type HostFileOperations } from './attachmentHost.ts'
import { StaleDefinition } from './botDefinition.ts'
import { ApiError } from './http.ts'
import {
    ensurePictureScope,
    openPictureScope,
    pictureUri,
    portraitPicture,
    readPictureJson,
    refusePicture,
    sendPicture,
    spacePicturePath,
    type PictureBytes,
} from './picture.ts'

export type PortraitChoice = { uri: string } | { problem: string } | null

export type PortraitSave = {
    args: Record<string, unknown>
    uploaded: { scope: AttachmentScope; botId: string; fileId: string } | null
    previousFile: string | null
}

type StagedPortrait = {
    uri: string
    picture: PictureBytes
    scope: AttachmentScope
    botId?: string
}

const pickProblem = 'Choose a PNG, JPEG, or WebP picture that can be read.'

export function createPortraitStage(gateway: AttachmentGateway, files: HostFileOperations | undefined) {
    let staged: StagedPortrait | null = null
    const stop = gateway.onReset(() => {
        staged = null
    })

    return {
        dispose() {
            stop()
            staged = null
        },
        stage(scope: AttachmentScope, botId: string, picture: PictureBytes): { uri: string } {
            ensurePictureScope(gateway, scope)
            const uri = pictureUri(picture)
            staged = { uri, picture, scope, botId }
            return { uri }
        },
        clearBot(botId: string) {
            if (staged?.botId === botId) staged = null
        },
        async choose(args: Record<string, unknown> = {}): Promise<PortraitChoice> {
            const scope = openPictureScope(gateway, args)
            if (!files?.pick) throw new Error('Choose a file first.')
            const picked = await files.pick({ purpose: 'portrait' })
            ensurePictureScope(gateway, scope)
            if (picked == null) return null
            if (isPickProblem(picked)) return { problem: picked.problem }
            if (!isFileHandle(picked)) throw new Error('The file could not be read.')
            const bound = bindFileHandle(picked, scope, () => gateway.scope())
            try {
                const rules = await loadFileLimit(gateway, scope)
                const refusal = localPortraitRefusal(bound, rules)
                if (refusal) return { problem: refusal }
                const bytes = await readHandle(bound, rules)
                ensurePictureScope(gateway, scope)
                const picture = portraitPicture(bytes)
                if ('problem' in picture) return picture
                const uri = pictureUri(picture)
                staged = { uri, picture, scope }
                return { uri }
            } catch (error) {
                if (error instanceof AttachmentScopeChanged) throw error
                if (error instanceof ApiError) return { problem: error.message }
                if (error instanceof Error) return { problem: error.message }
                return { problem: pickProblem }
            } finally {
                await Promise.resolve(bound.release()).catch(() => {})
            }
        },
        async prepareSave(args: Record<string, unknown>): Promise<PortraitSave> {
            const scope = openPictureScope(gateway, args)
            const botId = typeof args.bot === 'string' ? args.bot : ''
            if (!isUuid(botId)) throw new Error('Choose a bot first.')
            const previousFile = typeof args.previousFile === 'string' && args.previousFile ? args.previousFile : null
            if (previousFile && !isUuid(previousFile)) throw new Error('The saved picture could not be read.')
            const changing = Boolean(previousFile) || (typeof args.portrait === 'string' && args.portrait.length > 0)
            if (!changing) return { args, uploaded: null, previousFile }
            const currentFile = await currentPicture(gateway, scope, botId, args, Boolean(previousFile))
            if (previousFile && previousFile !== (currentFile ?? '')) {
                throw new StaleDefinition(['avatar'])
            }
            if (typeof args.portrait === 'string' && args.portrait) {
                if (isUuid(args.portrait)) {
                    return { args: { ...args, portrait: args.portrait }, uploaded: null, previousFile }
                }
                const held = staged
                if (!held || held.uri !== args.portrait || !sameScope(held.scope, scope) || (held.botId && held.botId !== botId)) {
                    throw new Error('Choose a picture first.')
                }
                const fileId = await uploadPortrait(gateway, scope, botId, held.picture)
                return {
                    args: { ...args, portrait: fileId },
                    uploaded: { scope, botId, fileId },
                    previousFile,
                }
            }
            if (previousFile && !('portrait' in args)) {
                return { args: { ...args, portrait: null }, uploaded: null, previousFile }
            }
            return { args, uploaded: null, previousFile }
        },
        keepSave(save: PortraitSave) {
            if (save.uploaded || save.previousFile) staged = null
        },
        async rollbackSave(save: PortraitSave) {
            const uploaded = save.uploaded
            if (!uploaded) return
            try {
                const controller = new AbortController()
                const response = await sendPicture(
                    gateway,
                    uploaded.scope,
                    'DELETE',
                    spacePicturePath(
                        uploaded.scope,
                        `/bots/${encodeURIComponent(uploaded.botId)}/look/files/${encodeURIComponent(uploaded.fileId)}`,
                    ),
                    undefined,
                    controller.signal,
                    'application/json',
                    true,
                )
                if (response.status !== 204 && response.status !== 404 && !response.ok) {
                    await refusePicture(response)
                }
            } catch {
                // An unkept upload is swept by the server if this delete cannot run.
            }
        },
    }
}

async function currentPicture(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    botId: string,
    args: Record<string, unknown>,
    live = false,
): Promise<string | null> {
    const saved = args.saved
    if (!live && saved && typeof saved === 'object' && !Array.isArray(saved)) {
        const avatar = (saved as { avatar?: { fileId?: unknown } }).avatar
        if (avatar && typeof avatar === 'object') {
            return typeof avatar.fileId === 'string' && avatar.fileId ? avatar.fileId : null
        }
    }
    const controller = new AbortController()
    const response = await sendPicture(
        gateway,
        scope,
        'GET',
        spacePicturePath(scope, `/bots/${encodeURIComponent(botId)}/definition`),
        undefined,
        controller.signal,
        'application/json',
    )
    if (response.status === 404) throw new ApiError(404, 'That bot is not available.')
    if (!response.ok) throw await refusePicture(response)
    const value = await readPictureJson(response)
    ensurePictureScope(gateway, scope)
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The server’s answer could not be read.')
    const avatar = (value as { avatar?: { fileId?: unknown } }).avatar
    return avatar && typeof avatar.fileId === 'string' && avatar.fileId ? avatar.fileId : null
}

async function uploadPortrait(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    botId: string,
    picture: PictureBytes,
): Promise<string> {
    const controller = new AbortController()
    const response = await sendPicture(
        gateway,
        scope,
        'POST',
        spacePicturePath(scope, `/bots/${encodeURIComponent(botId)}/look/picture?name=${encodeURIComponent('bot-picture.png')}`),
        chunkedBody(picture.bytes),
        controller.signal,
        'application/json',
    )
    if (response.status === 404) throw new ApiError(404, 'That bot is not available.')
    if (!response.ok) throw await refusePicture(response)
    const value = await readPictureJson(response)
    ensurePictureScope(gateway, scope)
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The server’s answer could not be read.')
    const id = (value as { id?: unknown }).id
    if (typeof id !== 'string' || !isUuid(id)) throw new Error('The server’s answer could not be read.')
    return id
}

async function loadFileLimit(gateway: AttachmentGateway, scope: AttachmentScope): Promise<number> {
    const controller = new AbortController()
    const response = await sendPicture(
        gateway,
        scope,
        'GET',
        spacePicturePath(scope, '/files/rules'),
        undefined,
        controller.signal,
        'application/json',
    )
    if (!response.ok) throw await refusePicture(response)
    const limit = fileRuleBytes(await readPictureJson(response))
    ensurePictureScope(gateway, scope)
    return limit
}

function localPortraitRefusal(handle: ScopedFileHandle, maxFileBytes: number): string | null {
    if (!Number.isSafeInteger(handle.size) || handle.size < 0) return 'The file could not be read.'
    if (handle.size > maxFileBytes) return 'This file is larger than the most this server takes.'
    if (handle.width && handle.height && handle.height > 0 && handle.width > Math.floor(32_000_000 / handle.height)) {
        return 'This picture has more than 32 million pixels.'
    }
    return null
}

async function readHandle(handle: ScopedFileHandle, limit: number): Promise<Uint8Array> {
    const chunks: Uint8Array[] = []
    let total = 0
    const signal = new AbortController().signal
    for await (const chunk of handle.read(signal)) {
        total += chunk.byteLength
        if (total > limit) throw new Error('This file is larger than the most this server takes.')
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

function chunkedBody(bytes: Uint8Array): UploadBody {
    let offset = 0
    return {
        length: bytes.byteLength,
        async next(signal) {
            if (signal.aborted) {
                const error = new Error('The upload was cancelled.')
                error.name = 'AbortError'
                throw error
            }
            if (offset >= bytes.byteLength) return null
            const next = bytes.slice(offset, offset + attachmentReadBytes)
            offset += next.byteLength
            return next
        },
    }
}
