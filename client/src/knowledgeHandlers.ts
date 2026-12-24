// Shared TypeScript transport for knowledge pages and the state of the search index.
//
// Each action sends one request with no automatic retries. The server's own sentence is kept when it
// refuses a change, because it names the field or the limit. Dates go back exactly as they came.

import { attachmentReadBytes, bindFileHandle, fileRuleBytes, isUuid, type AttachmentScope } from './attachmentBounds.ts'
import type { AttachmentGateway, UploadBody } from './attachmentHandlers.ts'
import { isFileHandle, isPickProblem, type HostFileOperations } from './attachmentHost.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { saveDownload } from './conversationExport.ts'
import { ApiError } from './http.ts'
import {
    archiveName, changeKinds, knowledgeGone,
    type ChangedPage, type ChangeKind, type ImportKept, type ImportReview, type KnowledgeBase, type KnowledgeBases,
    type KnowledgeGraph, type KnowledgePage, type KnowledgeView, type PageChange, type PageChangeDetail, type PageFound,
    type PageHistory, type PageListed, type PageVersion, type SearchIndex,
} from './knowledge.ts'
import {
    ensurePictureScope, openPictureScope, readPictureJson, refusePicture, sendPicture, spacePicturePath,
} from './picture.ts'
import { decodeUtf8 } from './speech.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const knowledgeActions = [
    'knowledge',
    'createKnowledgeBase',
    'changeKnowledgeBase',
    'removeKnowledgeBase',
    'openBotKnowledge',
    'knowledgePages',
    'knowledgePage',
    'createKnowledgePage',
    'changeKnowledgePage',
    'approveKnowledgePage',
    'removeKnowledgePage',
    'knowledgeHistory',
    'knowledgeChange',
    'undoKnowledgeChange',
    'searchKnowledge',
    'knowledgeGraph',
    'exportKnowledge',
    'reviewKnowledgeImport',
    'importKnowledge',
    'knowledgeView',
    'memorySearch',
] as const

const writes = new Set([
    'createKnowledgeBase', 'changeKnowledgeBase', 'removeKnowledgeBase', 'createKnowledgePage', 'changeKnowledgePage',
    'approveKnowledgePage', 'removeKnowledgePage', 'undoKnowledgeChange',
])

export const importTooLarge = 'This import is larger than this server takes at once.'

// A review holds the start of every page, so it can be larger than other answers.
const reviewLimit = 64 * 1024 * 1024
/** The largest copy a client saves. It is larger than any base with the server's own limits. */
export const knowledgeCopyLimit = 200 * 1024 * 1024

type Args = Record<string, unknown>

/** `me` is the signed-in person, so that their own changes can be named without a list of people. */
export async function handleKnowledge(http: ScopedHttp, me: string, action: string, args: Args = {}): Promise<unknown> {
    const send = (method: string, path: string, body?: unknown) => call(http, action, method, path, body)
    switch (action) {
        case 'knowledge': return bases(await send('GET', 'knowledge'))
        case 'createKnowledgeBase': return base(await send('POST', 'knowledge', baseFields(args)))
        case 'changeKnowledgeBase': return base(await send('PUT', basePath(args), baseFields(args)))
        case 'removeKnowledgeBase':
            await send('DELETE', basePath(args))
            return null
        case 'openBotKnowledge': return base(await send('POST', `bots/${id(args, 'bot')}/knowledge`))
        case 'knowledgePages': return list(await send('GET', basePath(args) + '/pages')).map(listed)
        case 'knowledgePage': return page(await send('GET', pagePath(args)))
        case 'createKnowledgePage': return changed(await send('POST', basePath(args) + '/pages', pageFields(args)))
        case 'changeKnowledgePage':
            return changed(await send('PUT', pagePath(args), { ...pageFields(args), ...seen(args) }))
        case 'approveKnowledgePage': return changed(await send('POST', pagePath(args) + '/approve', seen(args)))
        case 'removeKnowledgePage': return changed(await send('DELETE', pagePath(args)))
        case 'knowledgeHistory': return history(await send('GET', basePath(args) + '/changes' + historyQuery(args)), me)
        case 'knowledgeChange': return changeDetail(await send('GET', changePath(args)), me)
        case 'undoKnowledgeChange': return changed(await send('POST', changePath(args) + '/undo'))
        case 'searchKnowledge': {
            const query = typeof args.query === 'string' ? args.query.trim() : ''
            // The words go in the body, so no address holds them.
            return query ? list(await send('POST', `${basePath(args)}/search`, { query })).map(found) : []
        }
        case 'knowledgeGraph': return graph(await send('GET', basePath(args) + '/graph'))
        case 'memorySearch': return index(await send('GET', 'memory-search'))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

/** Saves the archive with the base's own name. Screens receive a receipt, never the bytes. */
export function exportKnowledge(gateway: AttachmentGateway, files: HostFileOperations | undefined, args: Args = {}) {
    return saveDownload(gateway, files, {
        path: basePath(args) + '/export',
        limit: knowledgeCopyLimit,
        cannotSave: 'This device cannot save the copy.',
        missing: knowledgeGone,
        tooLarge: 'It is too large to save on this device.',
        unreadable: 'The server’s copy could not be read.',
        accepts: type => type === 'application/zip',
        contentType: 'application/zip',
        fallbackName: 'knowledge.zip',
        name: archiveName(typeof args.name === 'string' ? args.name : ''),
    })
}

/** The Markdown files of a folder a person chose, how many other files are beside them, and how many folders stayed closed. */
export type ChosenFolder = { files: { path: string; text: string }[]; others: number; closed?: number }
type Staged = { scope: AttachmentScope; base: string; body: Uint8Array | string; others: number; reviewed: string }

/** Holds the bytes between the review and the import, because the server must read the same ones twice. */
export function createKnowledgeImport(gateway: AttachmentGateway, files: HostFileOperations | undefined) {
    let staged: Staged | null = null
    const calls = new Set<AbortController>()
    const stop = gateway.onReset(clear)
    function clear() {
        staged = null
        for (const controller of calls) controller.abort()
    }
    async function within<T>(work: (signal: AbortSignal) => Promise<T>): Promise<T> {
        const controller = new AbortController()
        const timer = setTimeout(() => controller.abort(), gateway.timeoutMs ?? 100_000)
        calls.add(controller)
        try {
            return await work(controller.signal)
        } catch (error) {
            if (controller.signal.aborted) throw new Error('The import took too long. Try again.')
            throw error
        } finally {
            clearTimeout(timer)
            calls.delete(controller)
        }
    }
    async function post(scope: AttachmentScope, path: string, body: Uint8Array | string, signal: AbortSignal) {
        const response = await sendPicture(gateway, scope, 'POST', spacePicturePath(scope, '/' + path),
            typeof body === 'string' ? body : upload(body), signal, 'application/json')
        if (response.ok) {
            const value: unknown = JSON.parse(decodeUtf8(await response.bytes(reviewLimit, signal), unreadable))
            ensurePictureScope(gateway, scope)
            return value
        }
        const problem = await refusePicture(response)
        const silent = problem.message.startsWith('The server refused')
        if (response.status === 413) throw new ApiError(413, silent ? importTooLarge : problem.message)
        if (response.status === 404) throw new ApiError(404, knowledgeGone)
        if (silent) throw new ApiError(response.status, 'The server could not read the import. Try again.')
        throw problem
    }
    async function chosen(scope: AttachmentScope, signal: AbortSignal): Promise<Uint8Array | null> {
        if (!files?.pick) throw new Error('This device cannot open a file here.')
        const picked = await files.pick({ purpose: 'project' })
        ensurePictureScope(gateway, scope)
        if (picked === null) return null
        if (isPickProblem(picked)) throw new Error(picked.problem)
        if (!isFileHandle(picked)) throw new Error('The file could not be read.')
        const handle = bindFileHandle(picked, scope, () => gateway.scope())
        try {
            const rules = await sendPicture(gateway, scope, 'GET', spacePicturePath(scope, '/files/rules'), undefined,
                signal, 'application/json')
            if (!rules.ok) throw await refusePicture(rules)
            return await wholeFile(handle.read(signal), fileRuleBytes(await readPictureJson(rules)))
        } finally {
            await Promise.resolve(handle.release()).catch(() => {})
        }
    }
    return {
        dispose() {
            stop()
            clear()
        },
        /** Null when the person closed the file window. `again` reviews the files that are already chosen. */
        async review(args: Args = {}): Promise<ImportReview | null> {
            const scope = openPictureScope(gateway, args)
            const path = basePath(args)
            const last = args.again === true && staged?.base === path ? staged : null
            staged = null
            return within(async signal => {
                const folder = args.folder as ChosenFolder | undefined
                const body = last?.body ?? (folder ? JSON.stringify({ files: folder.files }) : await chosen(scope, signal))
                if (body === null) return null
                const others = last?.others ?? folder?.others ?? 0
                const answer = review(await post(scope, path + '/import-file/review', body, signal))
                staged = { scope, base: path, body, others, reviewed: answer.reviewed }
                return { ...answer, otherFiles: answer.otherFiles + others }
            })
        },
        async keep(args: Args = {}): Promise<ImportKept> {
            const scope = openPictureScope(gateway, args)
            const current = staged
            if (!current || current.base !== basePath(args) || current.reviewed !== args.reviewed)
                throw new Error('Review the import again before you keep it.')
            ensurePictureScope(gateway, current.scope)
            const query = `?reviewed=${encodeURIComponent(current.reviewed)}&replace=${args.replace === true}`
            const answer = await within(async signal =>
                kept(await post(scope, current.base + '/import-file' + query, current.body, signal)))
            staged = null
            return answer
        },
        forget: () => { staged = null },
    }
}

async function wholeFile(source: AsyncIterable<Uint8Array>, limit: number) {
    const parts: Uint8Array[] = []
    let size = 0
    for await (const part of source) {
        size += part.byteLength
        if (size > limit) throw new ApiError(413, importTooLarge)
        parts.push(part.slice())
    }
    const bytes = new Uint8Array(size)
    let at = 0
    for (const part of parts) {
        bytes.set(part, at)
        at += part.byteLength
    }
    return bytes
}

function upload(bytes: Uint8Array): UploadBody {
    let at = 0
    return {
        length: bytes.byteLength,
        async next() {
            const piece = bytes.subarray(at, at += attachmentReadBytes)
            return piece.byteLength ? piece : null
        },
    }
}

async function call(http: ScopedHttp, action: string, method: string, path: string, body?: unknown) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, `/api/spaces/${encodeURIComponent(http.spaceId)}/${path}`, body)
        if (result.status >= 200 && result.status < 300) return result.value
        throw new ApiError(result.status, `The server refused the request (${result.status}).`)
    } catch (error) {
        const status = error instanceof ApiError ? error.status : 0
        const words = error instanceof Error && !error.message.startsWith('The server refused the request') ? error.message : ''
        if (status === 401) throw new ApiError(401, 'Sign in before continuing.')
        if (status === 403) throw new ApiError(403, 'Only an owner or admin can change a shared knowledge base.')
        if (status === 404) throw new ApiError(404, knowledgeGone)
        if (status >= 400 && status < 500 && words) throw error
        if (status === 503 && words && action === 'searchKnowledge') throw error
        throw new ApiError(status, writes.has(action) ? 'The server did not confirm the change. Try again.'
            : 'The server did not answer. Try again.')
    }
}

function id(args: Args, name: string) {
    const value = args[name]
    if (typeof value !== 'string' || !isUuid(value)) throw new Error(`Choose a ${name} first.`)
    return value
}

const basePath = (args: Args) => {
    if (typeof args.base !== 'string' || !isUuid(args.base)) throw new Error('Choose a knowledge base first.')
    return `knowledge/${args.base}`
}
const pagePath = (args: Args) => `${basePath(args)}/pages/${id(args, 'page')}`
const changePath = (args: Args) => `${basePath(args)}/changes/${id(args, 'change')}`

function historyQuery(args: Args) {
    const query = new URLSearchParams()
    if (args.page !== undefined) query.set('page', id(args, 'page'))
    if (typeof args.before === 'number') query.set('before', String(args.before))
    const text = query.toString()
    return text && '?' + text
}

function baseFields(args: Args) {
    if (typeof args.name !== 'string' || !Array.isArray(args.bots)) throw new Error('Enter a name and choose the bots.')
    return { name: args.name, bots: args.bots.map(bot) }
}

function pageFields(args: Args) {
    const { path, title, text } = args
    if (typeof path !== 'string' || typeof title !== 'string' || typeof text !== 'string')
        throw new Error('Enter a title, a path and the text.')
    return { path, title, text }
}

function seen(args: Args) {
    return { expectedUpdatedAt: words(args.updatedAt) }
}

function bot(value: unknown) {
    const item = record(value)
    return { botId: words(item.botId), canWrite: flag(item.canWrite) }
}

function base(value: unknown): KnowledgeBase {
    const item = record(value)
    return {
        id: words(item.id), name: optional(item.name), botId: optional(item.botId), bots: list(item.bots).map(bot),
        pages: whole(item.pages), unchecked: whole(item.unchecked), updatedAt: words(item.updatedAt),
    }
}

function bases(value: unknown): KnowledgeBases {
    const item = record(value)
    return {
        bases: list(item.bases).map(base), pages: whole(item.pages), maxPages: limit(item.maxPages),
        maxPageCharacters: limit(item.maxPageCharacters),
    }
}

function listed(value: unknown): PageListed {
    const item = record(value)
    return { ...place(item), tainted: flag(item.tainted), updatedAt: words(item.updatedAt) }
}

function place(value: unknown) {
    const item = record(value)
    return { id: words(item.id), path: words(item.path), title: words(item.title) }
}

function page(value: unknown): KnowledgePage {
    const item = record(value)
    const source = item.source == null ? null : record(item.source)
    return {
        ...listed(item),
        baseId: words(item.baseId),
        text: words(item.text),
        source: source && {
            threadId: optional(source.threadId), messageId: optional(source.messageId),
            fileId: optional(source.fileId), fileName: optional(source.fileName),
        },
        links: list(item.links).map(row => {
            const link = record(row)
            return { path: words(link.path), id: optional(link.id), title: optional(link.title) }
        }),
        linkedFrom: list(item.linkedFrom).map(place),
        createdAt: words(item.createdAt),
    }
}

function changed(value: unknown): ChangedPage {
    const item = record(value)
    return { page: item.page == null ? null : page(item.page), changeId: optional(item.changeId) }
}

function change(value: unknown, me: string): PageChange {
    const item = record(value)
    const kind = words(item.kind) as ChangeKind
    if (!changeKinds.includes(kind)) throw unreadable()
    const userId = optional(item.userId)
    return {
        id: words(item.id), number: whole(item.number), pageId: words(item.pageId), operationId: words(item.operationId),
        kind, path: words(item.path), title: words(item.title), userId, botId: optional(item.botId),
        threadId: optional(item.threadId), at: words(item.at), mine: !!userId && userId.toLowerCase() === me.toLowerCase(),
    }
}

function history(value: unknown, me: string): PageHistory {
    const item = record(value)
    return { changes: list(item.changes).map(row => change(row, me)), older: limit(item.older) }
}

function version(value: unknown): PageVersion | null {
    if (value == null) return null
    const item = record(value)
    return { path: words(item.path), title: words(item.title), text: words(item.text), tainted: flag(item.tainted) }
}

function changeDetail(value: unknown, me: string): PageChangeDetail {
    const item = record(value)
    return { change: change(item.change, me), before: version(item.before), after: version(item.after) }
}

function found(value: unknown): PageFound {
    const item = record(value)
    return {
        ...place(item), tainted: flag(item.tainted), snippet: words(item.snippet),
        matches: list(item.matches).map(row => ({ start: whole(record(row).start), length: whole(record(row).length) })),
    }
}

function graph(value: unknown): KnowledgeGraph {
    const item = record(value)
    return {
        pages: list(item.pages).map(listed),
        links: list(item.links).map(row => {
            const link = record(row)
            return { from: words(link.from), to: optional(link.to), path: words(link.path) }
        }),
    }
}

function review(value: unknown): ImportReview {
    const item = record(value)
    return {
        reviewed: words(item.reviewed),
        pages: list(item.pages).map(row => {
            const part = record(row)
            const kind = part.change
            if (kind !== 'new' && kind !== 'replaces' && kind !== 'same') throw unreadable()
            return {
                path: words(part.path), title: words(part.title), text: words(part.text), cut: flag(part.cut),
                change: kind, problem: optional(part.problem),
            }
        }),
        otherFiles: whole(item.otherFiles),
        problem: optional(item.problem),
    }
}

function kept(value: unknown): ImportKept {
    const item = record(value)
    return {
        created: whole(item.created), replaced: whole(item.replaced), leftOut: whole(item.leftOut),
        changeId: optional(item.changeId),
    }
}

function index(value: unknown): SearchIndex {
    const item = record(value)
    return { state: words(item.state), sentence: words(item.sentence) }
}

/** What the device kept about the screen. Anything unknown is left out. */
export function readKnowledgeView(raw: string | null): KnowledgeView {
    if (!raw) return {}
    try {
        const { base, asList, open } = record(JSON.parse(raw))
        return {
            ...(typeof base === 'string' && isUuid(base) && { base }),
            ...(typeof asList === 'boolean' && { asList }),
            ...(Array.isArray(open) && { open: open.filter((row): row is [string, number] =>
                Array.isArray(row) && isUuid(String(row[0])) && Number.isSafeInteger(row[1]) && row[1] > 0) }),
        }
    } catch {
        return {}
    }
}

function record(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function list(value: unknown): unknown[] {
    if (!Array.isArray(value)) throw unreadable()
    return value
}

function words(value: unknown): string {
    if (typeof value !== 'string') throw unreadable()
    return value
}

function optional(value: unknown): string | null {
    return value == null ? null : words(value)
}

function flag(value: unknown): boolean {
    if (typeof value !== 'boolean') throw unreadable()
    return value
}

function whole(value: unknown): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw unreadable()
    return value
}

function limit(value: unknown): number | null {
    return value == null ? null : whole(value)
}

function unreadable() {
    return new ApiError(0, 'The server’s knowledge could not be read.')
}
