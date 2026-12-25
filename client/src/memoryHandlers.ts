import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    botIdOf,
    forgetTextOf,
    noteIdOf,
    noteTextOf,
    readMemory,
    readNote,
    readReceipt,
    undoOf,
} from './memory.ts'

export const memoryActions = ['memory', 'addNote', 'changeNote', 'forgetNote', 'restoreNote', 'keepBotPrivate'] as const

export async function handleMemory(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    const botId = botIdOf(args)
    if (action === 'memory') {
        return readMemory(await call(http, 'GET', memoryPath(http, botId)))
    }
    if (action === 'addNote') {
        return readNote(await call(http, 'POST', memoryPath(http, botId, '/notes'), { text: noteTextOf(args) }))
    }
    if (action === 'changeNote') {
        const noteId = noteIdOf(args)
        return readNote(
            await call(http, 'PUT', memoryPath(http, botId, `/notes/${encodeURIComponent(noteId)}`), {
                text: noteTextOf(args),
            }),
        )
    }
    if (action === 'forgetNote') {
        const noteId = noteIdOf(args)
        return readReceipt(
            await call(http, 'POST', memoryPath(http, botId, `/notes/${encodeURIComponent(noteId)}/forget`), {
                text: forgetTextOf(args),
            }),
        )
    }
    if (action === 'restoreNote') {
        return readNote(await call(http, 'POST', memoryPath(http, botId, '/notes/restore'), { undo: undoOf(args) }))
    }
    if (action === 'keepBotPrivate') {
        await call(http, 'PUT', memoryPath(http, botId, '/private'), {
            private: args.private === true,
            removeShared: args.removeShared === true,
        })
        return
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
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

function memoryPath(http: ScopedHttp, botId: string, rest = ''): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}/memory${rest}`
}
