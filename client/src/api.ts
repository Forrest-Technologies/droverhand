import type { Activity, Bot, History, Message } from './client.ts'
import { createSession, type ClientOptions } from './session.ts'
import { followRun, type RunEnvelope } from './sse.ts'
import {
    activityOf,
    applyRunEvent,
    liveRun,
    messagePageLimit,
    projectBots,
    projectHistory,
    projectMessage,
    projectPerson,
    projectThread,
} from './view.ts'

export type WatchEnd = { status: string; reason?: string }

export type SendInput = {
    text?: string
    whenBusy?: string
    fileIds?: string[]
    quoteId?: string
}

export function createDroverClient(options: ClientOptions & { sleep?: (ms: number, signal: AbortSignal) => Promise<void> }) {
    const session = createSession(options)
    const subscriptions = new Map<number, AbortController>()
    session.onReset(() => {
        for (const controller of subscriptions.values()) controller.abort()
        subscriptions.clear()
    })

    function spacePath(rest = ''): string {
        const space = session.spaceId
        if (!space) throw new Error('Choose a space first.')
        return `/api/spaces/${encodeURIComponent(space)}${rest}`
    }

    return {
        bind: (address: string) => session.bind(address),
        useSpace: (account: string, space: string) => session.useSpace(account, space),
        origin: () => session.origin,
        signIn: async (email: string, password: string) => projectPerson(await session.signIn(email, password)),
        restore: async () => {
            const signed = await session.restore()
            return signed ? projectPerson(signed) : null
        },
        signOut: () => session.signOut(),
        subscribe(id: number): AbortSignal {
            const previous = subscriptions.get(id)
            if (previous) previous.abort()
            const controller = new AbortController()
            subscriptions.set(id, controller)
            return controller.signal
        },
        cancel(id: number) {
            const controller = subscriptions.get(id)
            if (!controller) return
            subscriptions.delete(id)
            controller.abort()
        },
        async listBots(): Promise<Bot[]> {
            const result = await session.request('GET', spacePath('/bots'))
            return projectBots(result.value)
        },
        async openMainThread(botId: string) {
            const result = await session.request('PUT', spacePath(`/bots/${encodeURIComponent(botId)}/main-thread`))
            return projectThread(result.value)
        },
        async history(threadId: string, cursor: { before?: string; around?: string } = {}): Promise<History> {
            if (cursor.before && cursor.around) throw new Error('Ask for a page by one of before and around.')
            const root = spacePath(`/threads/${encodeURIComponent(threadId)}`)
            const query = cursor.around
                ? `?around=${encodeURIComponent(cursor.around)}`
                : cursor.before
                  ? `?before=${encodeURIComponent(cursor.before)}&limit=${messagePageLimit}`
                  : `?limit=${messagePageLimit}`
            const [thread, page] = await Promise.all([
                session.request('GET', root),
                session.request('GET', `${root}/messages/page${query}`),
            ])
            return projectHistory(projectThread(thread.value), page.value, session.person?.userId ?? '')
        },
        async sendMessage(threadId: string, input: SendInput): Promise<{ message: Message; run: string }> {
            const body: Record<string, unknown> = {}
            if (typeof input.text === 'string' && input.text) body.text = input.text
            if (input.whenBusy === 'steer' || input.whenBusy === 'queue') body.whenBusy = input.whenBusy
            if (input.fileIds && input.fileIds.length > 0) body.fileIds = input.fileIds
            if (input.quoteId) body.quote = { threadId, messageId: input.quoteId }
            const result = await session.request('POST', spacePath(`/threads/${encodeURIComponent(threadId)}/messages`), body)
            const record = result.value
            if (!record || typeof record !== 'object') throw new Error('The server’s message could not be read.')
            const sent = record as { message?: unknown; run?: { id?: unknown } }
            if (!sent.run || typeof sent.run.id !== 'string') throw new Error('The server’s message could not be read.')
            return { message: projectMessage(sent.message, session.person?.userId ?? ''), run: sent.run.id }
        },
        async cancelRun(runId: string): Promise<{ status: string }> {
            const result = await session.request('POST', spacePath(`/runs/${encodeURIComponent(runId)}/cancel`))
            const record = result.value
            if (!record || typeof record !== 'object' || typeof (record as { status?: unknown }).status !== 'string') {
                throw new Error('The server’s run could not be read.')
            }
            return { status: (record as { status: string }).status }
        },
        async watchRun(runId: string, signal: AbortSignal, onActivity: (activity: Activity) => void): Promise<WatchEnd> {
            const live = liveRun()
            const path = spacePath(`/runs/${encodeURIComponent(runId)}`)
            let release = () => {}
            const emit = () => onActivity(activityOf(live))
            try {
                return await followRun({
                    rootRunId: runId,
                    afterSeq: 0,
                    signal,
                    sleep: options.sleep,
                    onConnection(reconnecting) {
                        live.reconnecting = reconnecting
                        emit()
                    },
                    onEvent(event: RunEnvelope) {
                        if (applyRunEvent(live, event, runId) === 'view') emit()
                    },
                    async open(lastSeq, streamSignal) {
                        release()
                        const opened = await session.openStream(`${path}/events`, lastSeq, streamSignal)
                        release = opened.release
                        return opened.response
                    },
                    async readRun() {
                        const result = await session.request('GET', path)
                        const record = result.value
                        if (!record || typeof record !== 'object') return null
                        const run = record as { status?: unknown; lastEventSeq?: unknown; statusReason?: unknown }
                        if (typeof run.status !== 'string' || typeof run.lastEventSeq !== 'number') return null
                        return {
                            status: run.status,
                            lastEventSeq: run.lastEventSeq,
                            reason: typeof run.statusReason === 'string' ? run.statusReason : undefined,
                        }
                    },
                })
            } finally {
                release()
            }
        },
    }
}
