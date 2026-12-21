import { apiUrl } from './origin.ts'
import type { FetchLike, FetchResponse } from './http.ts'
import { loopbackHttpOrigin, readServerAddress, type ServerAddress } from './serverAddress.ts'

export const preflightTimeoutMs = 15_000

const browserLocked = 'The browser stays on this server.'

export type ServerCheckOptions = {
    address: string
    fetch: FetchLike
    timeoutMs: number
    lockedOrigin?: string | null
}

type PublicAnswer = {
    status: number
    value: unknown
    json: boolean
}

/** Asks a typed address whether it is a DroverHand server. Binds and remembers nothing. */
export async function checkServerAddress(options: ServerCheckOptions): Promise<{ address: string }> {
    const read = readServerAddress(options.address)
    if (options.lockedOrigin && read.origin !== options.lockedOrigin && loopbackHttpOrigin(read.origin) !== options.lockedOrigin) {
        throw new Error(browserLocked)
    }
    const candidates = originsToTry(read, options.lockedOrigin)
    let lastError: unknown
    for (const origin of candidates) {
        try {
            if (await answersAsDrover(origin, options.fetch, options.timeoutMs)) return { address: origin }
            throw new Error(notDrover(read.host))
        } catch (error) {
            lastError = error
            if (!canTryLoopbackHttp(read, origin, candidates, error)) throw classify(error, read)
        }
    }
    throw classify(lastError, read)
}

function originsToTry(read: ServerAddress, lockedOrigin?: string | null): string[] {
    if (lockedOrigin) return [lockedOrigin]
    if (read.loopback && read.schemeOmitted) {
        const http = loopbackHttpOrigin(read.origin)
        return http ? [read.origin, http] : [read.origin]
    }
    return [read.origin]
}

function canTryLoopbackHttp(
    read: ServerAddress,
    origin: string,
    candidates: string[],
    error: unknown,
): boolean {
    if (!read.loopback || !read.schemeOmitted) return false
    if (candidates[candidates.length - 1] === origin) return false
    return isNetworkFailure(error)
}

async function answersAsDrover(origin: string, fetch: FetchLike, timeoutMs: number): Promise<boolean> {
    const setup = await getPublic(origin, '/api/setup', fetch, timeoutMs)
    if (setup.status === 200) return isSetupStatus(setup)
    if (setup.status !== 404) throw statusError(setup.status, origin)
    const registration = await getPublic(origin, '/api/register', fetch, timeoutMs)
    if (registration.status === 200) return isRegistrationStatus(registration)
    if (registration.status !== 404) throw statusError(registration.status, origin)
    const session = await getPublic(origin, '/api/session', fetch, timeoutMs)
    if (session.status === 401) return true
    if (session.status >= 500 || session.status === 429) throw statusError(session.status, origin)
    return false
}

async function getPublic(
    origin: string,
    path: string,
    fetch: FetchLike,
    timeoutMs: number,
): Promise<PublicAnswer> {
    const url = apiUrl(origin, path)
    const gate = deadline(timeoutMs)
    let response: FetchResponse
    try {
        response = await fetch(url, {
            method: 'GET',
            headers: publicHeaders(),
            redirect: 'manual',
            credentials: 'omit',
            signal: gate.signal,
        })
    } catch (error) {
        gate.release()
        if (gate.timedOut()) throw timeoutError()
        throw error
    }
    try {
        if (response.type === 'opaqueredirect' || response.status === 0 || (response.status >= 300 && response.status < 400)) {
            await drain(response)
            throw new Error('The server redirected the request.')
        }
        const json = isJson(response)
        if (response.status === 200) {
            const text = await response.text()
            if (!json || !text) return { status: 200, value: undefined, json: false }
            try {
                return { status: 200, value: JSON.parse(text) as unknown, json: true }
            } catch {
                return { status: 200, value: undefined, json: false }
            }
        }
        await drain(response)
        return { status: response.status, value: undefined, json }
    } finally {
        gate.release()
    }
}

function publicHeaders(): Headers {
    const headers = new Headers()
    headers.set('Accept', 'application/json')
    return headers
}

function isSetupStatus(answer: PublicAnswer): boolean {
    if (!answer.json || !answer.value || typeof answer.value !== 'object') return false
    return typeof (answer.value as Record<string, unknown>).requiresCode === 'boolean'
}

function isRegistrationStatus(answer: PublicAnswer): boolean {
    if (!answer.json || !answer.value || typeof answer.value !== 'object' || !('termsVersion' in answer.value)) {
        return false
    }
    const version = (answer.value as Record<string, unknown>).termsVersion
    return version === null || typeof version === 'string'
}

function isJson(response: FetchResponse): boolean {
    const type = response.headers.get('content-type') ?? ''
    return type.includes('application/json') || type.includes('application/problem+json')
}

function statusError(status: number, origin: string): Error {
    const host = hostOf(origin)
    if (status === 429) return new Error('Too many attempts. Wait a minute and try again.')
    if (status >= 500) return new Error(`${host} could not be checked. Try again.`)
    return new Error(notDrover(host))
}

function classify(error: unknown, read: ServerAddress): Error {
    if (error instanceof Error && knownSentence(error.message, read.host)) return error
    if (isCertificate(error)) {
        return new Error(
            `This device does not trust the certificate of ${read.host}. Add the certificate, or the authority that issued it, to this device, then try again.`,
        )
    }
    if (read.typedHttp) {
        return new Error(
            `${read.host} did not answer over HTTPS. This app connects to another machine only over HTTPS, so your password is not readable on the network. Put the server behind HTTPS and use that address.`,
        )
    }
    if (isTimeout(error)) return new Error(timedOut(read.host))
    if (isNameMissing(error)) {
        return new Error(`No server was found at ${read.host}. Check the spelling, and that this device is on the right network.`)
    }
    if (isRefused(error)) {
        return new Error(`${read.host} did not accept the connection. Check that DroverHand is running and that the port is right.`)
    }
    return new Error(`Could not connect to ${read.host}. Check the address and the network, then try again.`)
}

function knownSentence(message: string, host: string): boolean {
    return (
        message === browserLocked ||
        message === 'The server redirected the request.' ||
        message === 'Too many attempts. Wait a minute and try again.' ||
        message === notDrover(host) ||
        message === `${host} could not be checked. Try again.` ||
        message === timedOut(host) ||
        message.startsWith(`${host} did not answer over HTTPS.`) ||
        message.startsWith('This device does not trust the certificate of ') ||
        message.startsWith('No server was found at ') ||
        message.startsWith(`${host} did not accept the connection.`) ||
        message.startsWith('Enter the address of ') ||
        message.startsWith('That is not a server address.')
    )
}

function notDrover(host: string): string {
    return `${host} answered, but not as a DroverHand server. Check the address.`
}

function timedOut(host: string): string {
    return `${host} did not answer within 15 seconds. Check the network, then try again.`
}

function timeoutError(): Error {
    const error = new Error('The request ran out of time.')
    error.name = 'TimeoutError'
    return error
}

function isTimeout(error: unknown): boolean {
    return error instanceof Error && (error.name === 'TimeoutError' || error.name === 'AbortError' || /ran out of time/i.test(error.message))
}

function isNetworkFailure(error: unknown): boolean {
    if (!(error instanceof Error)) return true
    if (knownSentence(error.message, hostFromMessage(error.message))) return false
    return isTimeout(error) || isCertificate(error) || isNameMissing(error) || isRefused(error) || error.name === 'TypeError'
}

function hostFromMessage(message: string): string {
    const match = /^(\S+) /.exec(message)
    return match?.[1] ?? ''
}

function isCertificate(error: unknown): boolean {
    return hasToken(error, [
        'CERT_',
        'UNABLE_TO_VERIFY',
        'DEPTH_ZERO_SELF_SIGNED',
        'ERR_TLS',
        'certificate',
        'SSL',
        'Trust anchor',
        'CertPath',
    ])
}

function isNameMissing(error: unknown): boolean {
    return hasToken(error, ['ENOTFOUND', 'EAI_AGAIN', 'ERR_NAME_NOT_RESOLVED', 'Unable to resolve host', 'getaddrinfo'])
}

function isRefused(error: unknown): boolean {
    return hasToken(error, ['ECONNREFUSED', 'ECONNRESET', 'Connection refused', 'Failed to connect'])
}

function hasToken(error: unknown, tokens: string[]): boolean {
    for (const text of errorText(error)) {
        if (tokens.some((token) => text.includes(token))) return true
    }
    return false
}

function errorText(error: unknown): string[] {
    const texts: string[] = []
    let current: unknown = error
    const seen = new Set<unknown>()
    while (current && typeof current === 'object' && !seen.has(current)) {
        seen.add(current)
        const record = current as { message?: unknown; code?: unknown; cause?: unknown }
        if (typeof record.code === 'string') texts.push(record.code)
        if (typeof record.message === 'string') texts.push(record.message)
        current = record.cause
    }
    return texts
}

function hostOf(origin: string): string {
    try {
        return new URL(origin).host
    } catch {
        return origin
    }
}

async function drain(response: FetchResponse) {
    if (response.body?.cancel) {
        await response.body.cancel().catch(() => {})
        return
    }
    await response.text().catch(() => {})
}

function deadline(timeoutMs: number): { signal: AbortSignal; timedOut: () => boolean; release: () => void } {
    const controller = new AbortController()
    let expired = false
    const timer = setTimeout(() => {
        expired = true
        const expiredRequest = new Error('The request ran out of time.')
        expiredRequest.name = 'AbortError'
        controller.abort(expiredRequest)
    }, timeoutMs)
    return {
        signal: controller.signal,
        timedOut: () => expired,
        release() {
            clearTimeout(timer)
        },
    }
}
