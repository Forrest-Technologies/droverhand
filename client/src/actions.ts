import type { Activity, Params, Request, Signal } from './client.ts'
import { createDroverClient } from './api.ts'
import type { ClientOptions } from './session.ts'

/** Pilot actions this transport speaks over HTTP. Every other inventory name stays on the pilot gateway. */
export const implementedActions = [
    'address',
    'bots',
    'history',
    'login',
    'logout',
    'resume',
    'send',
    'stop',
    'unwatch',
    'watch',
] as const

export function createApiTransport(
    options: ClientOptions & { sleep?: (ms: number, signal: AbortSignal) => Promise<void> },
): Request {
    const client = createDroverClient(options)
    const implemented = new Set<string>(implementedActions)
    return async function transport<T>(
        action: string,
        args: Params = {},
        onEvent?: (event: Activity | Signal) => void,
    ): Promise<T> {
        if (!implemented.has(action)) {
            return Promise.reject(new Error(`The shared client has no HTTP mapping for '${action}' yet.`))
        }
        return dispatch(client, action, args, onEvent) as Promise<T>
    }
}

async function dispatch(
    client: ReturnType<typeof createDroverClient>,
    action: string,
    args: Params,
    onEvent: Parameters<Request>[2],
): Promise<unknown> {
    if (action === 'address') return client.origin()
    if (action === 'login') {
        const address = text(args, 'address', 'Choose a server first.')
        const email = text(args, 'email', 'Enter an email and a password.')
        const password = text(args, 'password', 'Enter an email and a password.')
        client.bind(address)
        return client.signIn(email, password)
    }
    if (action === 'resume') {
        client.bind(text(args, 'address', 'Choose a server first.'))
        return client.restore()
    }
    if (action === 'logout') return client.signOut()
    if (action === 'unwatch') {
        const subscription = args.subscription
        if (typeof subscription === 'number') client.cancel(subscription)
        return undefined
    }
    scope(client, args)
    if (action === 'bots') return client.listBots()
    if (action === 'history') {
        return client.history(text(args, 'thread', 'Choose a conversation first.'), {
            before: optional(args, 'before'),
            around: optional(args, 'around'),
        })
    }
    if (action === 'send') {
        const files = Array.isArray(args.files) ? args.files.filter((item): item is string => typeof item === 'string') : []
        return client.sendMessage(text(args, 'thread', 'Choose a conversation first.'), {
            text: typeof args.text === 'string' ? args.text : undefined,
            whenBusy: typeof args.busy === 'string' ? args.busy : undefined,
            fileIds: files,
            quoteId: typeof args.quote === 'string' ? args.quote : undefined,
        })
    }
    if (action === 'stop') return client.cancelRun(text(args, 'run', 'There is no run to stop.'))
    if (action === 'watch') {
        const subscription = args.subscription
        if (typeof subscription !== 'number') throw new Error('Choose a subscription first.')
        const signal = client.subscribe(subscription)
        return client.watchRun(text(args, 'run', 'There is no run to watch.'), signal, (activity) => onEvent?.(activity))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function scope(client: ReturnType<typeof createDroverClient>, args: Params) {
    const account = args.account
    const space = args.space
    if (typeof account !== 'string' || typeof space !== 'string') throw new Error('Choose an account and a space first.')
    client.useSpace(account, space)
}

function text(args: Params, name: string, missing: string): string {
    const value = args[name]
    if (typeof value !== 'string' || !value.trim()) throw new Error(missing)
    return value
}

function optional(args: Params, name: string): string | undefined {
    const value = args[name]
    return typeof value === 'string' && value ? value : undefined
}
