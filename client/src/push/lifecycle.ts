import {
    expoExchangeFailed,
    expoExchangeUnreachable,
    expoNativeDenied,
    expoNativePermissionNeeded,
    expoNativeRegisterFailed,
    expoNativeUnavailable,
    expoNativeUnconfigured,
} from '../expoNative.ts'
import { ApiError } from '../http.ts'
import type { SecretStore } from '../session.ts'
import { consentKey, createPushStore, readOwner, type PushOwner } from './store.ts'
import { readExpoPushToken } from './token.ts'
import { readExpoWake, type ExpoWakeDecision } from './wake.ts'

export type ExpoPushStatus = 'unconfigured' | 'signed-out' | 'off' | 'on'

export type ExpoPushState = {
    status: ExpoPushStatus
    problem: string | null
}

export type ExpoPushSession = {
    origin: string | null
    person: { userId: string } | null
    request(method: string, path: string, body?: unknown, headers?: Record<string, string>): Promise<{ status: number; value: unknown }>
}

export type ExpoPushOptions = {
    session: ExpoPushSession
    store: SecretStore
    /** False when this build has no Expo project. Enable, sync, and rotate then fail closed. */
    configured: boolean
    createPreviewKey?: () => Promise<string>
    createInstallationId?: () => Promise<string>
    /** Host reads the current Expo token. Called only after the person opts in. */
    readToken(): Promise<string | null>
}

const unconfigured = 'This app cannot turn notifications on yet.'
const signedOut = 'Sign in before continuing.'
export const pushRegistrationRefused = 'Notifications could not be turned on for this device.'
export const pushUnreachable = 'Couldn’t connect. Try again.'
const refused = pushRegistrationRefused
const unreachable = pushUnreachable
const safeHostErrors = new Set([
    expoExchangeFailed,
    expoExchangeUnreachable,
    expoNativeDenied,
    expoNativePermissionNeeded,
    expoNativeRegisterFailed,
    expoNativeUnavailable,
    expoNativeUnconfigured,
    refused,
    unreachable,
    unconfigured,
    signedOut,
])

export function createExpoPush(options: ExpoPushOptions) {
    const saved = createPushStore(options.store, options.createInstallationId)
    let chain = Promise.resolve()

    function run<T>(work: () => Promise<T>): Promise<T> {
        // Bind consent to the account that initiated the action, even while queued.
        const owner = ownerNow()
        const next = chain.then(() => {
            requireOwner(owner)
            return work()
        })
        chain = next.then(
            () => undefined,
            () => undefined,
        )
        return next
    }

    function ownerNow(): PushOwner | null {
        return readOwner(options.session.origin, options.session.person?.userId)
    }

    function requireOwner(owner: PushOwner | null): void {
        const current = ownerNow()
        if (current?.origin !== owner?.origin || current?.userId !== owner?.userId) {
            throw new Error('The session changed. Try again.')
        }
    }

    function signedIn(): boolean {
        return ownerNow() !== null
    }

    async function stateNow(problem: string | null = null): Promise<ExpoPushState> {
        if (!options.configured) return { status: 'unconfigured', problem: problem ?? unconfigured }
        const owner = ownerNow()
        if (!owner) return { status: 'signed-out', problem: problem ?? signedOut }
        if (await saved.consented(owner)) return { status: 'on', problem }
        return { status: 'off', problem }
    }

    const previewAccount = 'drover.push.preview'
    async function previewKey(owner: PushOwner): Promise<string | undefined> {
        if (!options.createPreviewKey) return
        const raw = await options.store.get(previewAccount)
        if (!raw) return
        const saved = JSON.parse(raw)
        if (saved.origin === owner.origin && saved.userId === owner.userId && typeof saved.key === 'string') return saved.key
    }

    async function register(owner: PushOwner, token: string): Promise<void> {
        const installationId = await saved.installation()
        const key = await options.createPreviewKey?.()
        requireOwner(owner)
        try {
            await options.session.request('PUT', '/api/push/expo', { token, installationId },
                key ? { 'Push-Preview-Key': key } : undefined)
        } catch (error) {
            throw failure(error)
        }
        const current = ownerNow()
        if (!current || current.origin !== owner.origin || current.userId !== owner.userId) {
            await saved.forget(owner).catch(() => {})
            throw new Error('The session changed. Try again.')
        }
        if (key) {
            await options.store.set(previewAccount, JSON.stringify({
                ...owner, key, consent: consentKey(owner),
                level: 'drover.notificationContent.' + JSON.stringify([owner.origin, owner.userId]),
            }))
        }
        await saved.rememberToken(owner, token)
        await saved.rememberConsent(owner)
    }

    async function forgetServer(installationId: string): Promise<void> {
        try {
            await options.session.request('DELETE', `/api/push/expo/${encodeURIComponent(installationId)}`)
        } catch (error) {
            if (error instanceof ApiError && (error.status === 404 || error.status === 401)) return
            throw failure(error)
        }
    }

    async function drop(owner: PushOwner | null): Promise<void> {
        if (owner) {
            const installationId = await saved.installation().catch(() => null)
            if (installationId && ownerNow()?.origin === owner.origin && ownerNow()?.userId === owner.userId) {
                await forgetServer(installationId)
            }
            if (options.createPreviewKey) await options.store.remove(previewAccount)
            await saved.forget(owner)
        }
    }

    return {
        state(): Promise<ExpoPushState> {
            return run(() => stateNow())
        },
        /** Records consent for this origin and user, then registers the current token. Never called at launch. */
        enable(): Promise<ExpoPushState> {
            return run(async () => {
                if (!options.configured) return stateNow(unconfigured)
                const owner = ownerNow()
                if (!owner) return stateNow(signedOut)
                const token = await currentToken()
                await register(owner, token)
                return stateNow()
            })
        },
        /** Turns notifications off for this origin and user. */
        disable(): Promise<ExpoPushState> {
            return run(async () => {
                const owner = ownerNow()
                await drop(owner)
                return stateNow()
            })
        },
        /**
         * Call before sign-out or an account switch, while the current session can still authenticate.
         * Forgets consent for that origin and user even when the server cannot be reached.
         */
        leave(): Promise<void> {
            return run(async () => {
                const owner = ownerNow()
                try {
                    if (owner && await saved.consented(owner)) await drop(owner)
                } catch {
                    if (options.createPreviewKey) await options.store.remove(previewAccount).catch(() => {})
                    if (owner) await saved.forget(owner).catch(() => {})
                }
            })
        },
        /** Re-registers a rotated token only when this origin and user already opted in. */
        rotate(token: string): Promise<ExpoPushState> {
            return run(async () => {
                if (!options.configured) return stateNow(unconfigured)
                const owner = ownerNow()
                if (!owner) return stateNow(signedOut)
                if (!(await saved.consented(owner))) return stateNow()
                const next = readExpoPushToken(token)
                if ((await saved.savedToken(owner)) === next) return stateNow()
                await register(owner, next)
                return stateNow()
            })
        },
        /**
         * After restore, refresh a registration this origin and user already opted into.
         * Does nothing when consent is missing. Never asks for a token before that.
         */
        sync(): Promise<ExpoPushState> {
            return run(async () => {
                if (!options.configured) return stateNow(unconfigured)
                const owner = ownerNow()
                if (!owner) return stateNow(signedOut)
                if (!(await saved.consented(owner))) return stateNow()
                const token = await currentToken()
                if ((await saved.savedToken(owner)) === token && (!options.createPreviewKey || await previewKey(owner))) return stateNow()
                await register(owner, token)
                return stateNow()
            })
        },
        async previewTarget(data: unknown, space: string | null): Promise<string | undefined> {
            const owner = ownerNow()
            if (!owner || !space || !options.createPreviewKey || !readExpoWake(data, true).refreshInbox) return
            const ref = (data as { reference?: unknown }).reference
            if (typeof ref !== 'string' || !/^[A-Za-z0-9_-]{32,510}={0,2}$/.test(ref)) return
            if (!await saved.consented(owner)) return
            const key = await previewKey(owner)
            if (!key) return
            requireOwner(owner)
            const { value } = await options.session.request('GET', '/api/push/preview', undefined,
                { 'Push-Preview-Key': key, 'Push-Reference': ref })
            requireOwner(owner)
            const target = value as { spaceId?: string; threadId?: string }
            if (target?.spaceId === space && typeof target.threadId === 'string') return target.threadId
        },
        readWake(data: unknown): ExpoWakeDecision {
            return readExpoWake(data, signedIn())
        },
    }

    async function currentToken(): Promise<string> {
        let value: string | null
        try {
            value = await options.readToken()
        } catch (error) {
            // Unknown host text can contain a token. Only the fixed sentences above are safe to keep.
            if (error instanceof Error && safeHostErrors.has(error.message)) throw error
            throw new Error(refused)
        }
        return readExpoPushToken(value)
    }
}

function failure(error: unknown): Error {
    if (error instanceof ApiError) {
        if (error.status === 401) return new Error('Sign in again.')
        if (error.status === 404 || error.status === 501 || error.status === 503) return new Error(unconfigured)
        if (error.status === 0) return new Error(unreachable)
        return new Error(refused)
    }
    if (error instanceof Error && sessionChanged(error.message)) return error
    return new Error(unreachable)
}

function sessionChanged(message: string): boolean {
    return (
        message === 'The session changed. Try again.' ||
        message === 'The server changed before the request was sent.' ||
        message === 'This request belongs to another account.' ||
        message === 'Choose a server first.'
    )
}
