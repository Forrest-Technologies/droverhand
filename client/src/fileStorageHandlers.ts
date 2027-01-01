import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readFileStorage, storageBody } from './fileStorage.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const fileStorageActions = ['fileStorage', 'testFileStorage', 'saveFileStorage'] as const

/** What went wrong, in fixed words. Nothing from the request or the server's answer is repeated. */
export class StorageProblem extends Error {
    readonly status: number

    constructor(status: number, message: string) {
        super(message)
        this.name = 'StorageProblem'
        this.status = status
    }

    /** No answer says whether the server acted. */
    get unconfirmed() {
        return this.status === 0 || this.status >= 500
    }
}

export async function handleFileStorage(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/file-storage`
    if (action === 'fileStorage') return readFileStorage(await call(http, action, 'GET', path))
    if (action === 'saveFileStorage') {
        return readFileStorage(await call(http, action, 'PUT', path, storageBody(args.storage)))
    }
    if (action === 'testFileStorage') {
        await call(http, action, 'POST', path + '/test', storageBody(args.storage))
        return undefined
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, action: string, method: string, path: string, body?: unknown) {
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) throw new ApiError(result.status, 'Refused')
        return result.value
    } catch (error) {
        throw problem(action, error instanceof ApiError ? error.status : 0)
    }
}

function problem(action: string, status: number): StorageProblem {
    if (status === 400) {
        return new StorageProblem(status, 'The server didn’t accept these details. Check each field. ' +
            'A WebDAV address must also be one the server operator allows.')
    }
    if (status === 401) {
        return new StorageProblem(status, 'Your session ended. Sign in again to continue.')
    }
    if (status === 403) {
        return new StorageProblem(status, 'Only owners and admins of this space can manage storage.')
    }
    if (status === 503 && action !== 'saveFileStorage') {
        return new StorageProblem(status, 'Storage is unavailable. Check the details and the provider, then try again.')
    }
    if (action === 'saveFileStorage' && status >= 400 && status < 500) {
        return new StorageProblem(status, 'The server refused the save. Try again in a moment.')
    }
    const failed = {
        fileStorage: 'Couldn’t read the storage setting. Check your connection and try again.',
        testFileStorage: 'Couldn’t finish the test. Check your connection and try again.',
        saveFileStorage: 'Couldn’t confirm the save. Choose Check again before retrying.',
    }
    return new StorageProblem(status, failed[action as keyof typeof failed])
}
