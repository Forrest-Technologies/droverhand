// Imports a skill from a file on this device. The bytes stay here between the review and the import, so
// the server is sent the same ones twice. Screens receive a name and an id, never the bytes.

import {
    AttachmentScopeChanged,
    attachmentReadBytes,
    bindFileHandle,
    fileRuleBytes,
    sameScope,
    type AttachmentScope,
    type ScopedFileHandle,
} from './attachmentBounds.ts'
import type { AttachmentGateway, UploadBody } from './attachmentHandlers.ts'
import { isFileHandle, isPickProblem, type HostFileOperations } from './attachmentHost.ts'
import { ApiError, isAbort } from './http.ts'
import {
    ensurePictureScope as ensureScope,
    openPictureScope as openScope,
    readPictureJson as readJson,
    refusePicture as refused,
    sendPicture as send,
    spacePicturePath as spacePath,
} from './picture.ts'
import { imported, review, unreadable } from './skillAnswers.ts'
import { refusalOf } from './skillHandlers.ts'
import { decodeUtf8 } from './speech.ts'

export type ChosenSkillFile = { file: string; name: string }

const tooLarge = 'This file is larger than the most this server takes.'
// A review holds the text of every file, so it can be larger than other answers.
const answerLimit = 64 * 1024 * 1024

export function createSkillFileImport(gateway: AttachmentGateway, files?: HostFileOperations) {
    let held: { id: string; name: string; bytes: Uint8Array; scope: AttachmentScope } | undefined
    let picks = 0
    gateway.onReset(() => { held = undefined })

    return {
        takes(action: string, args: Record<string, unknown>) {
            return action === 'chooseSkillFile' || typeof args.file === 'string'
        },
        handle(action: string, args: Record<string, unknown>) {
            switch (action) {
                case 'chooseSkillFile': return choose()
                case 'reviewSkillImport': return post(action, args, '/review').then(review)
                case 'importSkills': return post(action, args, '').then(keep)
            }
            throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
        },
    }

    async function choose(): Promise<ChosenSkillFile | null> {
        const scope = openScope(gateway, {})
        if (!files?.pick) throw new Error('This device cannot choose a file.')
        const picked = await files.pick({ purpose: 'attachment' })
        ensureScope(gateway, scope)
        if (picked === null) return null
        if (isPickProblem(picked)) throw new Error(picked.problem)
        if (!isFileHandle(picked)) throw new Error('The file could not be read.')
        const handle = bindFileHandle(picked, scope, () => gateway.scope())
        try {
            const bytes = await limited(signal => read(handle, scope, signal))
            ensureScope(gateway, scope)
            held = { id: `skill-file-${++picks}`, name: handle.name, bytes, scope }
            return { file: held.id, name: held.name }
        } finally {
            await Promise.resolve(handle.release()).catch(() => {})
        }
    }

    async function read(handle: ScopedFileHandle, scope: AttachmentScope, signal: AbortSignal) {
        const rules = await send(gateway, scope, 'GET', spacePath(scope, '/files/rules'), undefined, signal, 'application/json')
        if (!rules.ok) throw await refused(rules)
        const limit = fileRuleBytes(await readJson(rules))
        if (handle.size > limit) throw new Error(tooLarge)
        const chunks: Uint8Array[] = []
        let total = 0
        for await (const chunk of handle.read(signal)) {
            total += chunk.byteLength
            if (total > limit) throw new Error(tooLarge)
            chunks.push(chunk)
        }
        return joined(chunks, total)
    }

    async function post(action: string, args: Record<string, unknown>, step: string) {
        const source = held
        if (!source || source.id !== args.file) throw new Error('Choose the file again.')
        const path = spacePath(source.scope, `/skills/import-file${step}?${query(source.name, args)}`)
        return limited(async signal => {
            const response = await send(gateway, source.scope, 'POST', path, body(source.bytes), signal, 'application/json')
            if (!response.ok) throw refusalOf(action, response.status,
                response.status === 413 ? new ApiError(413, tooLarge) : await refused(response))
            const answer = decodeUtf8(await response.bytes(answerLimit, signal), unreadable)
            ensureScope(gateway, source.scope)
            return JSON.parse(answer) as unknown
        })
    }

    function keep(answer: unknown) {
        const result = imported(answer)
        if (!result.review) held = undefined
        return result
    }

    async function limited<T>(work: (signal: AbortSignal) => Promise<T>) {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), gateway.timeoutMs ?? 100_000)
        const stop = gateway.onReset(() => controller.abort())
        try {
            return await work(controller.signal)
        } catch (error) {
            if (error instanceof AttachmentScopeChanged) throw new Error('The session changed. Try again.')
            if (isAbort(error)) throw new ApiError(0, 'The request ran out of time.')
            throw error
        } finally {
            clearTimeout(timer)
            stop()
        }
    }
}

function query(name: string, { folders, reviewed }: Record<string, unknown>) {
    const pairs = [['name', name]]
    if (Array.isArray(folders)) for (const folder of folders) pairs.push(['folders', String(folder)])
    if (typeof reviewed === 'string') pairs.push(['reviewed', reviewed])
    return pairs.map(([key, value]) => `${key}=${encodeURIComponent(value)}`).join('&')
}

function joined(chunks: Uint8Array[], total: number) {
    const bytes = new Uint8Array(total)
    let offset = 0
    for (const chunk of chunks) {
        bytes.set(chunk, offset)
        offset += chunk.byteLength
    }
    return bytes
}

function body(bytes: Uint8Array): UploadBody {
    let offset = 0
    return {
        length: bytes.byteLength,
        async next(signal) {
            if (signal.aborted) throw Object.assign(new Error('The upload was cancelled.'), { name: 'AbortError' })
            if (offset >= bytes.byteLength) return null
            const next = bytes.slice(offset, offset + attachmentReadBytes)
            offset += next.byteLength
            return next
        },
    }
}
