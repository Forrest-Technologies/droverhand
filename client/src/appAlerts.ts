// Live alerts use signed-in inbox transitions. A notification never authorizes an action.
import { shortText, type Level } from './notificationContent.ts'
import type { Bot, History, Request, Signal, Thread } from './client.ts'
import type { BotNotifySetting } from './botNotifyHandlers.ts'
import type { RunSummaryView } from './runDetail.ts'

type AlertHost = {
    show(title: string, body: string, ticket: number, portrait?: number): void
    listen(open: (ticket: number) => void): { remove(): void }
}
type Chat = Pick<Thread, 'id' | 'botId' | 'activeRunId' | 'attention'>
/** `run` is set when only that run can say whether it was stopped. */
export type Alert = { thread: string; bot: string; kind: keyof typeof words; run?: string }

let show: AlertHost | undefined

export function bindAppAlerts(host: AlertHost) {
    show = host
}

export function appAlerts(): AlertHost | undefined {
    return show
}

const words = {
    waiting: ['needs your approval', 'Open DroverHand to answer.', 'Approval needed'],
    input: ['needs your input', 'Open DroverHand to respond.', 'Input needed'],
    failed: ['could not finish', 'Open DroverHand to see why.', 'Run failed'],
    finished: ['finished', 'Open DroverHand to read the reply.', 'Reply ready'],
} as const

const order = ['waiting', 'input', 'failed', 'finished'] as const

/**
 * What a burst of signals is worth telling, most important first. The signals also cover a
 * bot's own helpers and stopped runs, so the chat list read after them decides.
 */
export function alertsFor(
    signals: readonly Signal[],
    before: readonly Chat[],
    after: readonly Chat[],
    open?: string,
): Alert[] {
    const ended = new Set(signals.filter((signal) => signal.kind === 'run.finished').map((signal) => signal.threadId))
    const named = new Set(signals.map((signal) => signal.threadId))
    // A long burst arrives as one reconnection, which no longer names its chats.
    const missed = signals.some((signal) => signal.kind === 'reconnected')
    const found: Alert[] = []
    for (const chat of after) {
        const now = chat.attention
        const last = before.find((item) => item.id === chat.id)
        const old = last?.attention
        if (!now) continue
        const bot = chat.botId
        if (now.waitingForYou) {
            if (old ? !old.waitingForYou : named.has(chat.id)) {
                const approval = signals.some(signal => signal.threadId === chat.id && signal.kind === 'approval.waiting')
                found.push({ thread: chat.id, bot, kind: approval ? 'waiting' : 'input' })
            }
        } else if (now.failed) {
            if (old ? !old.failed : named.has(chat.id)) found.push({ thread: chat.id, bot, kind: 'failed' })
        } else if (chat.activeRunId) continue
        else if (now.hasNew && (ended.has(chat.id) || (missed && old && !old.hasNew))) found.push({ thread: chat.id, bot, kind: 'finished' })
        // The open chat can be marked as read before this list arrives.
        else if (chat.id === open && ended.has(chat.id) && last?.activeRunId) found.push({ thread: chat.id, bot, kind: 'finished', run: last.activeRunId })
    }
    return found.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind))
}

export type Notice = { title: string; body: string; thread: string; level: Level; name?: string; event?: string; preview?: string }

async function detail(request: Request, alert: Alert, thread: Thread) {
    if (alert.kind === 'finished') {
        const page = await request<History>('history', { thread: thread.id }).catch(() => undefined)
        if (page?.summary.id === thread.id && page.summary.botId === thread.botId &&
            page.summary.lastActivityAt === thread.lastActivityAt) {
            const last = page.messages.at(-1)
            if (last?.role === 'assistant' && !last.withheld && !last.pending && last.text) return shortText(last.text)
        }
    }
    return alert.kind === 'input' ? '' : shortText(thread.title)
}

/** Choose the first notice that is still true and whose bot the person did not mute. */
export async function prepareAlert(
    request: Request, alerts: readonly Alert[], bots: readonly Pick<Bot, 'id' | 'name'>[],
    threads: readonly Thread[], level: Level,
): Promise<Notice | undefined> {
    for (const alert of alerts) {
        const target = threads.find(t => t.id === alert.thread && t.botId === alert.bot)
        if (!target) continue
        if (alert.run) {
            const run = await request<RunSummaryView>('run', { run: alert.run }).catch(() => undefined)
            if (run?.status !== 'completed') continue
        }
        const setting = await request<BotNotifySetting>('botNotify', { bot: alert.bot }).catch(() => undefined)
        if (!setting?.notifies) continue
        const thread = target.id
        if (level === 'private') return { title: 'DroverHand', body: 'Open the app to see an update.', thread, level }
        const [verb, fallback, event] = words[alert.kind]
        const name = shortText(bots.find(bot => bot.id === alert.bot)?.name) || 'A bot'
        const preview = level === 'detailed' ? await detail(request, alert, target) : undefined
        return { title: name + ' ' + verb, body: preview || fallback, thread, level, name, event, preview }
    }
}
