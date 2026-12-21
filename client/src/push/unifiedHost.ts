import type { SecretStore } from '../session.ts'
import { readOwner, type PushOwner } from './store.ts'

export type UnifiedPushDistributor = { id: string; name: string }

export type UnifiedPushNativeStatus = {
    available: boolean
    permission: string
    selected?: string
    installed: boolean
    endpoint?: string
    reported?: string
    unreported?: boolean
}

export type UnifiedPushRegistration = {
    endpoint: string
    publicKey: string
    authSecret: string
}

export type UnifiedPushHost = {
    available(): boolean
    distributors(): Promise<UnifiedPushDistributor[]>
    status(): Promise<UnifiedPushNativeStatus>
    requestPermission(): Promise<string>
    register(distributor: string, vapid: string, origin: string, userId: string): Promise<UnifiedPushRegistration>
    subscription(): Promise<UnifiedPushRegistration | null>
    markReported(endpoint: string): Promise<void>
    unregister(): Promise<void>
    readPendingWake(): Promise<unknown>
    clearPendingWake(): Promise<void>
}

export function unifiedConsentKey(owner: PushOwner): string {
    return `drover.push.unified.consent:${encodeURIComponent(owner.origin)}:${encodeURIComponent(owner.userId)}`
}

export function unifiedDistributorKey(owner: PushOwner): string {
    return `drover.push.unified.distributor:${encodeURIComponent(owner.origin)}:${encodeURIComponent(owner.userId)}`
}

export function unifiedEndpointKey(owner: PushOwner): string {
    return `drover.push.unified.endpoint:${encodeURIComponent(owner.origin)}:${encodeURIComponent(owner.userId)}`
}

export function createUnifiedPushStore(store: SecretStore) {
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
        owner: readOwner,
        async consented(owner: PushOwner): Promise<boolean> {
            return (await read(unifiedConsentKey(owner))) === 'on'
        },
        async remember(owner: PushOwner, distributor: string, endpoint: string): Promise<void> {
            await write(unifiedDistributorKey(owner), distributor)
            await write(unifiedEndpointKey(owner), endpoint)
            await write(unifiedConsentKey(owner), 'on')
        },
        async distributor(owner: PushOwner): Promise<string | null> {
            return read(unifiedDistributorKey(owner))
        },
        async endpoint(owner: PushOwner): Promise<string | null> {
            return read(unifiedEndpointKey(owner))
        },
        async forget(owner: PushOwner): Promise<void> {
            await remove(unifiedConsentKey(owner))
            await remove(unifiedDistributorKey(owner))
            await remove(unifiedEndpointKey(owner))
        },
    }
}
