// Notifications that an open app shows itself, for a system without a push channel.
// They name the bot and never what it wrote, because they can appear over a shared screen.

import type { Bot, Request, Signal, Thread } from './client.ts'
import type { BotNotifySetting } from './botNotifyHandlers.ts'
import type { RunSummaryView } from './runDetail.ts'

export type ShowAlert = (title: string, body: string) => void
type Chat = Pick<Thread, 'id' | 'botId' | 'activeRunId' | 'attention'>
/** `run` is set when only that run can say whether it was stopped. */
export type Alert = { bot: string; kind: keyof typeof words; run?: string }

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

const order = ['waiting', 'failed', 'finished'] as const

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
            if (old ? !old.waitingForYou : named.has(chat.id)) found.push({ bot, kind: 'waiting' })
        } else if (now.failed) {
            if (old ? !old.failed : named.has(chat.id)) found.push({ bot, kind: 'failed' })
        } else if (chat.activeRunId) continue
        else if (now.hasNew && (ended.has(chat.id) || (missed && old && !old.hasNew))) found.push({ bot, kind: 'finished' })
        // The open chat can be marked as read before this list arrives.
        else if (chat.id === open && ended.has(chat.id) && last?.activeRunId) found.push({ bot, kind: 'finished', run: last.activeRunId })
    }
    return found.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind))
}

/** Shows the first notice that is still true and whose bot the person did not mute. */
export async function sendAlert(request: Request, host: ShowAlert, alerts: readonly Alert[], bots: readonly Pick<Bot, 'id' | 'name'>[]) {
    for (const alert of alerts) {
        if (alert.run) {
            const run = await request<RunSummaryView>('run', { run: alert.run }).catch(() => undefined)
            if (run?.status !== 'completed') continue
        }
        const setting = await request<BotNotifySetting>('botNotify', { bot: alert.bot }).catch(() => undefined)
        if (setting?.notifies === false) continue
        const [verb, body] = words[alert.kind]
        return host(`${bots.find((bot) => bot.id === alert.bot)?.name ?? 'A bot'} ${verb}`, body)
    }
}
