import type { HostFileOperations } from './attachmentHost.ts'
import { isPickProblem } from './attachmentHost.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { encodeUtf8 } from './botTransfer.ts'
import { ApiError, TextBody } from './http.ts'
import { MemoryProblem, noteIdOf, noteTextOf, readNote } from './memory.ts'
import {
    readProposal,
    readKept,
    readSharedMemory,
    targetOf,
    textsOf,
    type NotesText,
    type Proposal,
} from './sharedMemory.ts'
import { decodeUtf8 } from './speech.ts'

export const sharedMemoryReads = ['aboutYou', 'proposeNotes', 'chooseNotesFile', 'saveNotesFile'] as const
export const sharedMemoryWrites = ['setChatNotes', 'undoChatNote', 'addAboutYou', 'changeAboutYou', 'removeAboutYou', 'keepNotes'] as const
export const sharedMemoryActions = [...sharedMemoryReads, ...sharedMemoryWrites] as const

// The server holds a text to its own limit, which an operator may raise. This only bounds what the device reads.
const largestFile = 25 * 1024 * 1024

export async function handleSharedMemory(
    http: ScopedHttp,
    files: HostFileOperations | undefined,
    action: string,
    args: Record<string, unknown> = {},
) {
    const notes = '/api/spaces/' + encodeURIComponent(http.spaceId) + '/me/memory'
    if (action === 'aboutYou') return readSharedMemory(await call(http, 'GET', notes))
    if (action === 'setChatNotes') {
        if (typeof args.always !== 'boolean') throw new MemoryProblem('Choose whether to allow notes.')
        await call(http, 'PUT', notes + '/chat-notes', { savesChatNotesWithoutAsking: args.always })
        return
    }
    if (action === 'undoChatNote') {
        const id = noteIdOf({ note: args.call })
        await call(http, 'POST', notes + '/chat-notes/' + encodeURIComponent(id) + '/undo')
        return
    }
    if (action === 'addAboutYou') return readNote(await call(http, 'POST', notes + '/notes', { text: noteTextOf(args) }))
    if (action === 'changeAboutYou') {
        // Sent back as it came: a Date would drop the microseconds the server compares.
        if (typeof args.changedAt !== 'string') throw new MemoryProblem('Read the notes again before changing one.')
        return readNote(await call(http, 'PUT', notes + '/notes/' + encodeURIComponent(noteIdOf(args)), {
            text: noteTextOf(args), expectedUpdatedAt: args.changedAt,
        }))
    }
    if (action === 'removeAboutYou') {
        await call(http, 'DELETE', notes + '/notes/' + encodeURIComponent(noteIdOf(args)))
        return undefined
    }
    if (action === 'proposeNotes') return propose(http, notes, args)
    if (action === 'keepNotes') {
        return readKept(await call(http, 'POST', notes + '/import/save', { target: targetOf(args), texts: textsOf(args) }))
    }
    if (action === 'chooseNotesFile') return chooseFile(files)
    if (action === 'saveNotesFile') return saveFile(files, args)
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function propose(http: ScopedHttp, notes: string, args: Record<string, unknown>): Promise<Proposal> {
    const text = noteTextOf(args)
    if (!text.trim()) throw new MemoryProblem('Paste a text or choose a file first.')
    const path = notes + '/import/propose?target=' + encodeURIComponent(targetOf(args))
    const body = new TextBody(text, args.markdown === true ? 'text/markdown' : 'text/plain')
    return readProposal(await call(http, 'POST', path, body))
}

async function chooseFile(files: HostFileOperations | undefined): Promise<NotesText | null> {
    if (!files?.pick) throw new MemoryProblem('This device cannot choose a file. Paste the text instead.')
    const picked = await files.pick({ purpose: 'attachment' })
    if (!picked) return null
    if (isPickProblem(picked)) throw new MemoryProblem(picked.problem)
    const chunks: Uint8Array[] = []
    let size = 0
    try {
        for await (const chunk of picked.read(new AbortController().signal)) {
            size += chunk.byteLength
            if (size > largestFile) throw new MemoryProblem('This file is too large. Choose a smaller file or paste the text.')
            chunks.push(chunk)
        }
    } finally {
        await picked.release()
    }
    const bytes = new Uint8Array(size)
    let at = 0
    for (const chunk of chunks) {
        bytes.set(chunk, at)
        at += chunk.byteLength
    }
    const text = decodeUtf8(bytes, () => new MemoryProblem('This file is not text that can be read.'))
    return { text: text.replace(/^\uFEFF/, ''), markdown: /\.(md|markdown)$/i.test(picked.name) }
}

async function saveFile(files: HostFileOperations | undefined, args: Record<string, unknown>) {
    if (typeof args.name !== 'string' || typeof args.text !== 'string') throw new MemoryProblem('There are no notes to save.')
    if (!files?.save) throw new MemoryProblem('This device cannot save files.')
    await files.save({ name: args.name, contentType: 'text/markdown', bytes: encodeUtf8(args.text) })
    return undefined
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}
