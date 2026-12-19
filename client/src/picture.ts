// Reads a space file as a data URI for App and Face. Bytes stay on the signed-in
// origin, account, and space. The cache is dropped when that scope resets.

import {
    AttachmentScopeChanged,
    fileRuleBytes,
    isUuid,
    maxImagePixels,
    sameScope,
    type AttachmentScope,
} from './attachmentBounds.ts'
import type { AttachmentFetchResponse, AttachmentGateway, UploadBody } from './attachmentHandlers.ts'
import { ApiError, isAbort } from './http.ts'
import { apiUrl, parseOrigin } from './origin.ts'

export const pictureCacheLimit = 32

export type PictureKind = 'image/png' | 'image/jpeg' | 'image/gif' | 'image/webp'

export type PictureBytes = {
    bytes: Uint8Array
    type: PictureKind
    width: number
    height: number
}

const portraitTypes = new Set<PictureKind>(['image/png', 'image/jpeg', 'image/webp'])

export function createPictureCache() {
    const held = new Map<string, Promise<string | null>>()

    return {
        read(scope: AttachmentScope, file: string, load: () => Promise<string | null>): Promise<string | null> {
            const key = cacheKey(scope, file)
            const existing = held.get(key)
            if (existing) return existing
            if (held.size >= pictureCacheLimit) {
                const oldest = held.keys().next().value
                if (oldest) held.delete(oldest)
            }
            const pending = load().then(
                (uri) => {
                    if (!uri) held.delete(key)
                    return uri
                },
                (error) => {
                    held.delete(key)
                    throw error
                },
            )
            held.set(key, pending)
            return pending
        },
        forget(scope: AttachmentScope, file: string) {
            held.delete(cacheKey(scope, file))
        },
        clear() {
            held.clear()
        },
    }
}

export async function readSpacePicture(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    file: string,
    signal: AbortSignal,
): Promise<string | null> {
    if (!isUuid(file)) throw new Error('Choose a file first.')
    const rules = await send(gateway, scope, 'GET', spacePath(scope, '/files/rules'), undefined, signal, 'application/json')
    if (!rules.ok) throw await refused(rules)
    const maxFileBytes = fileRuleBytes(await readJson(rules))
    ensure(gateway, scope)
    const response = await send(
        gateway,
        scope,
        'GET',
        spacePath(scope, `/files/${encodeURIComponent(file)}`),
        undefined,
        signal,
        '*/*',
    )
    if (response.status === 404) return null
    if (!response.ok) throw await refused(response)
    const declared = contentLength(response.headers.get('content-length'))
    if (declared !== null && declared > maxFileBytes) return null
    let bytes: Uint8Array
    try {
        bytes = await response.bytes(maxFileBytes, signal)
    } catch (error) {
        if (error instanceof Error && /larger than the limit/.test(error.message)) return null
        throw error
    }
    ensure(gateway, scope)
    const picture = readPictureBytes(bytes)
    if (!picture) return null
    return pictureUri(picture)
}

export function readPictureBytes(bytes: Uint8Array): PictureBytes | null {
    const type = pictureType(bytes)
    if (!type) return null
    const size = pictureSize(bytes, type)
    if (!size) return null
    if (pixelsExceed(size.width, size.height)) return null
    return { bytes, type, width: size.width, height: size.height }
}

export function portraitPicture(bytes: Uint8Array): PictureBytes | { problem: string } {
    const picture = readPictureBytes(bytes)
    if (!picture || !portraitTypes.has(picture.type)) {
        return { problem: 'Choose a PNG, JPEG, or WebP picture that can be read.' }
    }
    return picture
}

export function pictureUri(picture: PictureBytes): string {
    return `data:${picture.type};base64,${encodeBase64(picture.bytes)}`
}

export function pictureType(bytes: Uint8Array): PictureKind | null {
    if (bytes.length >= 8 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) {
        return 'image/png'
    }
    if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return 'image/jpeg'
    if (bytes.length >= 6 && bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46) return 'image/gif'
    if (
        bytes.length >= 12 &&
        bytes[0] === 0x52 &&
        bytes[1] === 0x49 &&
        bytes[2] === 0x46 &&
        bytes[3] === 0x46 &&
        bytes[8] === 0x57 &&
        bytes[9] === 0x45 &&
        bytes[10] === 0x42 &&
        bytes[11] === 0x50
    ) {
        return 'image/webp'
    }
    return null
}

export function openPictureScope(gateway: AttachmentGateway, args: Record<string, unknown>): AttachmentScope {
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

export async function sendPicture(
    gateway: AttachmentGateway,
    scope: AttachmentScope,
    method: string,
    path: string,
    body: string | UploadBody | undefined,
    signal: AbortSignal,
    accept: string,
    stale = false,
): Promise<AttachmentFetchResponse> {
    return send(gateway, scope, method, path, body, signal, accept, stale)
}

export async function readPictureJson(response: AttachmentFetchResponse): Promise<unknown> {
    return readJson(response)
}

export async function refusePicture(response: AttachmentFetchResponse): Promise<ApiError> {
    return refused(response)
}

export function ensurePictureScope(gateway: AttachmentGateway, scope: AttachmentScope) {
    ensure(gateway, scope)
}

export function spacePicturePath(scope: AttachmentScope, rest: string): string {
    return spacePath(scope, rest)
}

function cacheKey(scope: AttachmentScope, file: string): string {
    return `${scope.origin}\n${scope.userId}\n${scope.spaceId}\n${file}`
}

function pictureSize(bytes: Uint8Array, type: PictureKind): { width: number; height: number } | null {
    if (type === 'image/png') return pngSize(bytes)
    if (type === 'image/jpeg') return jpegSize(bytes)
    if (type === 'image/gif') return gifSize(bytes)
    return webpSize(bytes)
}

function pngSize(bytes: Uint8Array): { width: number; height: number } | null {
    if (bytes.length < 24) return null
    if (bytes[12] !== 0x49 || bytes[13] !== 0x48 || bytes[14] !== 0x44 || bytes[15] !== 0x52) return null
    return dimensions(read32(bytes, 16), read32(bytes, 20))
}

function gifSize(bytes: Uint8Array): { width: number; height: number } | null {
    if (bytes.length < 10) return null
    return dimensions(bytes[6]! | (bytes[7]! << 8), bytes[8]! | (bytes[9]! << 8))
}

function jpegSize(bytes: Uint8Array): { width: number; height: number } | null {
    let offset = 2
    while (offset + 8 < bytes.length) {
        if (bytes[offset] !== 0xff) return null
        const marker = bytes[offset + 1]!
        offset += 2
        if (marker === 0xd8 || marker === 0xd9 || (marker >= 0xd0 && marker <= 0xd7)) continue
        if (offset + 1 >= bytes.length) return null
        const length = (bytes[offset]! << 8) | bytes[offset + 1]!
        if (length < 2 || offset + length > bytes.length) return null
        if (marker >= 0xc0 && marker <= 0xc3) {
            if (length < 7) return null
            return dimensions((bytes[offset + 5]! << 8) | bytes[offset + 6]!, (bytes[offset + 3]! << 8) | bytes[offset + 4]!)
        }
        offset += length
    }
    return null
}

function webpSize(bytes: Uint8Array): { width: number; height: number } | null {
    if (bytes.length < 30) return null
    const chunk = String.fromCharCode(bytes[12]!, bytes[13]!, bytes[14]!, bytes[15]!)
    if (chunk === 'VP8X' && bytes.length >= 30) {
        const width = 1 + (bytes[24]! | (bytes[25]! << 8) | (bytes[26]! << 16))
        const height = 1 + (bytes[27]! | (bytes[28]! << 8) | (bytes[29]! << 16))
        return dimensions(width, height)
    }
    if (chunk === 'VP8 ' && bytes.length >= 30) {
        return dimensions(bytes[26]! | ((bytes[27]! & 0x3f) << 8), bytes[28]! | ((bytes[29]! & 0x3f) << 8))
    }
    if (chunk === 'VP8L' && bytes.length >= 25) {
        const bits = bytes[21]! | (bytes[22]! << 8) | (bytes[23]! << 16) | (bytes[24]! << 24)
        return dimensions((bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1)
    }
    return null
}

function dimensions(width: number, height: number): { width: number; height: number } | null {
    if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width <= 0 || height <= 0) return null
    return { width, height }
}

function pixelsExceed(width: number, height: number): boolean {
    if (height > maxImagePixels) return true
    return width > Math.floor(maxImagePixels / height)
}

function read32(bytes: Uint8Array, offset: number): number {
    return ((bytes[offset]! << 24) | (bytes[offset + 1]! << 16) | (bytes[offset + 2]! << 8) | bytes[offset + 3]!) >>> 0
}

function encodeBase64(bytes: Uint8Array): string {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    let out = ''
    for (let index = 0; index < bytes.byteLength; index += 3) {
        const a = bytes[index] ?? 0
        const b = bytes[index + 1]
        const c = bytes[index + 2]
        const triple = (a << 16) | ((b ?? 0) << 8) | (c ?? 0)
        out += alphabet[(triple >> 18) & 63]
        out += alphabet[(triple >> 12) & 63]
        out += b === undefined ? '=' : alphabet[(triple >> 6) & 63]
        out += c === undefined ? '=' : alphabet[triple & 63]
    }
    return out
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
    if (!stale) ensure(gateway, scope)
    const auth = await gateway.authorize(scope, method)
    if (!stale) ensure(gateway, scope)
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
    const record = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
    const title =
        typeof record.title === 'string' && record.title
            ? record.title
            : `The server refused the request (${response.status}).`
    const reason = typeof record.refusal === 'string' ? record.refusal : undefined
    return new ApiError(response.status, title, reason)
}

function ensure(gateway: AttachmentGateway, scope: AttachmentScope) {
    const current = gateway.scope()
    if (!current || !sameScope(current, scope)) throw new AttachmentScopeChanged()
}

function spacePath(scope: AttachmentScope, rest: string): string {
    return `/api/spaces/${encodeURIComponent(scope.spaceId)}${rest}`
}

function contentLength(value: string | null): number | null {
    if (!value || !/^[0-9]+$/.test(value)) return null
    const size = Number(value)
    return Number.isSafeInteger(size) ? size : null
}

function safeHeader(value: string) {
    if (!value || /[\0\r\n]/.test(value)) throw new Error('The request could not be sent.')
}

function abortReason(signal: AbortSignal): Error {
    if (signal.reason instanceof Error) return signal.reason
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}
