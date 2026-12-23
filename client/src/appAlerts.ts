// Notifications that an open app shows itself, for a system without a push channel.
// They name the bot and never what it wrote, because they can appear over a shared screen.

import type { Bot, Request, Signal, Thread } from './client.ts'
import type { BotNotifySetting } from './botNotifyHandlers.ts'

export type ShowAlert = (title: string, body: string) => void
type Chat = Pick<Thread, 'id' | 'botId' | 'activeRunId' | 'attention'>
export type Alert = { bot: string; kind: keyof typeof words }

let show: ShowAlert | undefined

export function bindAppAlerts(host: ShowAlert) {
    show = host
}

export function appAlerts(): ShowAlert | undefined {
    return show
}

const words = {
    waiting: ['needs your approval', 'Open DroverHand to answer.'],
    failed: ['could not finish', 'Open DroverHand to see why.'],
    finished: ['finished', 'Open DroverHand to read the reply.'],
} as const

/**
 * One notice for a burst of signals. The signals also cover a bot's own helpers and stopped
 * runs, so the chat list read after them decides what is worth a notice.
 */
export function alertFor(
    signals: readonly Signal[],
    before: readonly Chat[],
    after: readonly Chat[],
    open?: string,
): Alert | undefined {
    const ended = new Set(signals.filter((signal) => signal.kind === 'run.finished').map((signal) => signal.threadId))
    const named = new Set(signals.map((signal) => signal.threadId))
    // A long burst arrives as one reconnection, which no longer names its chats.
    const missed = signals.some((signal) => signal.kind === 'reconnected')
    const found: Partial<Record<Alert['kind'], Alert>> = {}
    for (const chat of after) {
        const now = chat.attention
        const old = before.find((item) => item.id === chat.id)?.attention
        if (!now) continue
        const kind = now.waitingForYou ? 'waiting' : now.failed ? 'failed' : 'finished'
        const fresh = kind === 'waiting' ? (old ? !old.waitingForYou : named.has(chat.id))
            : kind === 'failed' ? (old ? !old.failed : named.has(chat.id))
                // The open chat can be marked as read before this list arrives.
                : !chat.activeRunId && ((ended.has(chat.id) && (now.hasNew || chat.id === open)) || (missed && now.hasNew && old && !old.hasNew))
        if (fresh) found[kind] ??= { bot: chat.botId, kind }
    }
    return found.waiting ?? found.failed ?? found.finished
}

/** Shows the notice unless the person muted this bot. */
export async function sendAlert(request: Request, host: ShowAlert, alert: Alert, bots: readonly Pick<Bot, 'id' | 'name'>[]) {
    const setting = await request<BotNotifySetting>('botNotify', { bot: alert.bot }).catch(() => undefined)
    if (setting?.notifies === false) return
    const [verb, body] = words[alert.kind]
    host(`${bots.find((bot) => bot.id === alert.bot)?.name ?? 'A bot'} ${verb}`, body)
}
