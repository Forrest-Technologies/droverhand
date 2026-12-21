import { ApiError } from '../http.ts'
import type { SecretStore } from '../session.ts'
import type { PushOwner } from './store.ts'
import { readWebWake, type WebWakeDecision } from './webWake.ts'
import {
    createUnifiedPushStore,
    type UnifiedPushDistributor,
    type UnifiedPushHost,
    type UnifiedPushRegistration,
} from './unifiedHost.ts'

export type UnifiedPushStatus = 'unconfigured' | 'signed-out' | 'off' | 'on'

export type UnifiedPushState = {
    status: UnifiedPushStatus
    problem: string | null
    available: boolean
    permission: string
}

export type UnifiedPushOptionsResult = {
    distributors: UnifiedPushDistributor[]
    selected?: string
    problem?: string
}

export type UnifiedPushSession = {
    origin: string | null
    person: { userId: string } | null
    request(
        method: string,
        path: string,
        body?: unknown,
        headers?: Record<string, string>,
    ): Promise<{ status: number; value: unknown }>
}

export type UnifiedPushOptions = {
    session: UnifiedPushSession
    store: SecretStore
    host: UnifiedPushHost
}

const unconfigured = 'This app cannot turn notifications on yet.'
const signedOut = 'Sign in before continuing.'
const refused = 'Notifications could not be turned on for this device.'
const unreachable = 'Couldn’t connect. Try again.'
const blocked = 'Allow notifications for DroverHand, then check again.'
const missing = 'That notification distributor is not installed.'
const gone = 'The chosen notification distributor is no longer installed. Turn notifications off, then choose again.'
const choose = 'Choose a notification distributor.'

export function createUnifiedPush(options: UnifiedPushOptions) {
    const saved = createUnifiedPushStore(options.store)
    let chain = Promise.resolve()

    function run<T>(work: () => Promise<T>): Promise<T> {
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
        return saved.owner(options.session.origin, options.session.person?.userId)
    }

    function requireOwner(owner: PushOwner | null): void {
        const current = ownerNow()
        if (current?.origin !== owner?.origin || current?.userId !== owner?.userId) {
            throw new Error('The session changed. Try again.')
        }
    }

    async function nativeStatus() {
        try {
            return await options.host.status()
        } catch {
            return {
                available: false,
                permission: 'unavailable',
                installed: false,
            }
        }
    }

    async function stateNow(problem: string | null = null): Promise<UnifiedPushState> {
        if (!options.host.available()) {
            return { status: 'unconfigured', problem: problem ?? unconfigured, available: false, permission: 'unavailable' }
        }
        const native = await nativeStatus()
        const owner = ownerNow()
        if (!owner) {
            return {
                status: 'signed-out',
                problem: problem ?? signedOut,
                available: native.available,
                permission: native.permission,
            }
        }
        if (await saved.consented(owner)) {
            const selected = native.selected ?? (await saved.distributor(owner))
            const installed = selected ? native.installed || (await distributorInstalled(selected)) : false
            const nextProblem = problem ?? (!installed ? gone : native.permission === 'denied' ? blocked : null)
            return {
                status: 'on',
                problem: nextProblem,
                available: true,
                permission: native.permission,
            }
        }
        return { status: 'off', problem, available: true, permission: native.permission }
    }

    async function distributorInstalled(id: string): Promise<boolean> {
        const list = await options.host.distributors().catch(() => [])
        return list.some((item) => item.id === id)
    }

    async function publicKey(): Promise<string> {
        try {
            const result = await options.session.request('GET', '/api/push/key')
            const value = result.value
            if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(unconfigured)
            const record = value as { publicKey?: unknown }
            if (typeof record.publicKey !== 'string' || !record.publicKey) throw new Error(unconfigured)
            return record.publicKey
        } catch (error) {
            if (error instanceof Error && error.message === unconfigured) throw error
            throw failure(error)
        }
    }

    async function register(owner: PushOwner, device: UnifiedPushRegistration, previous: string | null): Promise<void> {
        try {
            if (previous && previous !== device.endpoint) {
                await options.session.request('POST', '/api/push/device/move', {
                    previousEndpoint: previous,
                    device,
                })
            } else {
                await options.session.request('PUT', '/api/push/device', device)
            }
        } catch (error) {
            throw failure(error)
        }
        const current = ownerNow()
        if (!current || current.origin !== owner.origin || current.userId !== owner.userId) {
            await saved.forget(owner).catch(() => {})
            throw new Error('The session changed. Try again.')
        }
        const distributor = (await options.host.status()).selected
        if (!distributor) throw new Error(refused)
        await saved.remember(owner, distributor, device.endpoint)
        await options.host.markReported(device.endpoint)
    }

    async function forgetServer(endpoint: string): Promise<void> {
        try {
            await options.session.request('POST', '/api/push/device/off', { endpoint })
        } catch (error) {
            if (error instanceof ApiError && (error.status === 404 || error.status === 401)) return
            throw failure(error)
        }
    }

    async function drop(owner: PushOwner | null): Promise<void> {
        if (!owner) {
            await options.host.unregister().catch(() => {})
            return
        }
        const native = await nativeStatus()
        const endpoint = native.endpoint ?? native.reported ?? (await saved.endpoint(owner).catch(() => null))
        if (endpoint && ownerNow()?.origin === owner.origin && ownerNow()?.userId === owner.userId) {
            await forgetServer(endpoint)
        }
        if (native.reported && native.reported !== endpoint) await forgetServer(native.reported).catch(() => {})
        await options.host.unregister().catch(() => {})
        await saved.forget(owner)
    }

    return {
        options(): Promise<UnifiedPushOptionsResult> {
            return run(async () => {
                if (!options.host.available()) return { distributors: [], problem: unconfigured }
                const owner = ownerNow()
                if (!owner) return { distributors: [], problem: signedOut }
                let distributors: UnifiedPushDistributor[]
                try {
                    distributors = await options.host.distributors()
                } catch {
                    return { distributors: [], problem: unconfigured }
                }
                const native = await nativeStatus()
                const selected = (await saved.consented(owner))
                    ? native.selected ?? (await saved.distributor(owner)) ?? undefined
                    : undefined
                if (selected && !distributors.some((item) => item.id === selected) && !native.installed) {
                    return { distributors, selected, problem: gone }
                }
                return selected ? { distributors, selected } : { distributors }
            })
        },
        state(): Promise<UnifiedPushState> {
            return run(() => stateNow())
        },
        enable(distributor: string): Promise<UnifiedPushState> {
            return run(async () => {
                if (!options.host.available()) return stateNow(unconfigured)
                const owner = ownerNow()
                if (!owner) return stateNow(signedOut)
                if (typeof distributor !== 'string' || !distributor.trim()) return stateNow(choose)
                const native = await nativeStatus()
                if (await saved.consented(owner)) {
                    const selected = native.selected ?? (await saved.distributor(owner))
                    if (selected === distributor) return stateNow()
                    return stateNow('Turn off notifications before choosing another distributor.')
                }
                const permission = await options.host.requestPermission()
                requireOwner(owner)
                if (permission !== 'granted') {
                    return {
                        status: 'off',
                        problem: permission === 'denied' ? blocked : refused,
                        available: true,
                        permission: permission === 'denied' ? 'denied' : permission,
                    }
                }
                if (!(await distributorInstalled(distributor))) return stateNow(missing)
                const vapid = await publicKey()
                requireOwner(owner)
                let device: UnifiedPushRegistration
                try {
                    device = await options.host.register(distributor, vapid, owner.origin, owner.userId)
                } catch (error) {
                    const problem = error instanceof Error ? error.message : refused
                    return stateNow(problem)
                }
                requireOwner(owner)
                try {
                    await register(owner, device, null)
                } catch (error) {
                    await options.host.unregister().catch(() => {})
                    throw error
                }
                return stateNow()
            })
        },
        disable(): Promise<UnifiedPushState> {
            return run(async () => {
                await drop(ownerNow())
                return stateNow()
            })
        },
        leave(): Promise<void> {
            return run(async () => {
                const owner = ownerNow()
                try {
                    if (owner && (await saved.consented(owner))) await drop(owner)
                    else await options.host.unregister().catch(() => {})
                } catch {
                    if (owner) await saved.forget(owner).catch(() => {})
                    await options.host.unregister().catch(() => {})
                }
            })
        },
        sync(): Promise<UnifiedPushState> {
            return run(() => syncNow())
        },
        readWake(data: unknown): WebWakeDecision {
            return readWebWake(data, ownerNow() !== null)
        },
        async authorize(data: unknown): Promise<boolean> {
            const decision = readWebWake(data, ownerNow() !== null)
            if (!decision.refreshInbox) return false
            const owner = ownerNow()
            if (!owner || owner.userId !== decision.wake.user) return false
            const native = await nativeStatus()
            const endpoint = native.reported ?? native.endpoint ?? (await saved.endpoint(owner))
            if (!endpoint) return false
            const query = new URLSearchParams({
                kind: decision.wake.kind,
                thread: decision.wake.thread,
                user: decision.wake.user,
            })
            try {
                const wake = await options.session.request('GET', `/api/push/wake?${query}`, undefined, {
                    'Push-Endpoint': endpoint,
                })
                if (wake.status === 403 || wake.status === 409) return false
                return true
            } catch (error) {
                if (error instanceof ApiError && (error.status === 403 || error.status === 409 || error.status === 401)) {
                    return false
                }
                return true
            }
        },
        consented(): Promise<boolean> {
            return run(async () => {
                const owner = ownerNow()
                return owner ? saved.consented(owner) : false
            })
        },
    }

    async function syncNow(): Promise<UnifiedPushState> {
        if (!options.host.available()) return stateNow(unconfigured)
        const owner = ownerNow()
        if (!owner) return stateNow(signedOut)
        if (!(await saved.consented(owner))) return stateNow()
        const native = await nativeStatus()
        if (!native.installed) return stateNow(gone)
        const device = await options.host.subscription().catch(() => null)
        if (!device) return stateNow(gone)
        const previous = native.reported ?? (await saved.endpoint(owner))
        if (native.unreported || (previous && previous !== device.endpoint) || !(await serverOn(owner, device.endpoint))) {
            await register(owner, device, previous && previous !== device.endpoint ? previous : null)
        }
        return stateNow()
    }

    async function serverOn(owner: PushOwner, endpoint: string): Promise<boolean> {
        try {
            const result = await options.session.request('POST', '/api/push/device/state', { endpoint })
            const value = result.value
            if (!value || typeof value !== 'object' || Array.isArray(value)) return false
            const record = value as { on?: unknown; accountId?: unknown }
            return record.on === true && record.accountId === owner.userId
        } catch (error) {
            if (error instanceof ApiError && error.status === 401) return false
            throw failure(error)
        }
    }
}

function failure(error: unknown): Error {
    if (error instanceof ApiError) {
        if (error.status === 401) return new Error('Sign in again.')
        if (error.status === 404 || error.status === 501 || error.status === 503) return new Error(unconfigured)
        if (error.status === 0) return new Error(unreachable)
        return new Error(refused)
    }
    if (error instanceof Error && known(error.message)) return error
    return new Error(unreachable)
}

function known(message: string): boolean {
    return (
        message === unconfigured ||
        message === missing ||
        message === gone ||
        message === choose ||
        message === blocked ||
        message === refused ||
        message === 'The session changed. Try again.' ||
        message === 'Sign in again.' ||
        message === 'Turn off notifications before choosing another distributor.'
    )
}
