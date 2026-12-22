import type { SecretStore } from '../session.ts'
import { parseOrigin } from '../origin.ts'
import { isExpoPushToken, isInstallationId, readInstallationId } from './token.ts'

const installationKey = 'drover.push.expo.installation'

export type PushOwner = { origin: string; userId: string }

export function consentKey(owner: PushOwner): string {
    return `drover.push.expo.consent:${segment(owner.origin)}:${segment(owner.userId)}`
}

export function tokenKey(owner: PushOwner): string {
    return `drover.push.expo.token:${segment(owner.origin)}:${segment(owner.userId)}`
}

export function readOwner(origin: string | null, userId: string | null | undefined): PushOwner | null {
    if (!origin || !userId) return null
    try {
        const parsed = parseOrigin(origin)
        if (parsed !== origin) return null
        return { origin: parsed, userId }
    } catch {
        return null
    }
}

export function createPushStore(store: SecretStore, nativeId?: () => Promise<string>) {
    async function read(key: string): Promise<string | null> {
        try {
            return await store.get(key)
        } catch {
            throw new Error('The device could not read the saved notification setting.')
        }
    }

    async function write(key: string, value: string): Promise<void> {
        try {
            await store.set(key, value)
        } catch {
            throw new Error('The device could not save the notification setting.')
        }
    }

    async function remove(key: string): Promise<void> {
        try {
            await store.remove(key)
        } catch {
            throw new Error('The device could not save the notification setting.')
        }
    }

    return {
        async installation(): Promise<string> {
            const saved = await read(installationKey)
            if (isInstallationId(saved)) return saved
            // Hermes has no Web Crypto. Use a fresh install UUID, never the Apple vendor identifier.
            const created = readInstallationId(nativeId ? await nativeId().catch(() => null) : createInstallationId())
            await write(installationKey, created)
            return created
        },
        async consented(owner: PushOwner): Promise<boolean> {
            return (await read(consentKey(owner))) === 'on'
        },
        async rememberConsent(owner: PushOwner): Promise<void> {
            await write(consentKey(owner), 'on')
        },
        async savedToken(owner: PushOwner): Promise<string | null> {
            const saved = await read(tokenKey(owner))
            return isExpoPushToken(saved) ? saved : null
        },
        async rememberToken(owner: PushOwner, token: string): Promise<void> {
            await write(tokenKey(owner), token)
        },
        async forget(owner: PushOwner): Promise<void> {
            await remove(consentKey(owner))
            await remove(tokenKey(owner))
        },
    }
}

function createInstallationId(): string {
    const webCrypto = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto
    if (typeof webCrypto?.randomUUID === 'function') return webCrypto.randomUUID()
    // Hermes has no Web Crypto, so fall back to a random version-4 id: it only has to be unique, and
    // the installation id is persisted once made.
    return '00000000-0000-4000-8000-000000000000'.replace(/0/g, () => Math.floor(Math.random() * 16).toString(16))
}

function segment(value: string): string {
    if (typeof value !== 'string' || value.length === 0) throw new Error('Sign in before continuing.')
    return encodeURIComponent(value)
}
