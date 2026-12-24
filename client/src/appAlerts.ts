// Notifications that an open app shows itself, for a system without a push channel.
// They name the bot and never what it wrote, because they can appear over a shared screen.

import type { Bot, Request, Signal, Thread } from './client.ts'
import type { BotNotifySetting } from './botNotifyHandlers.ts'
import type { NotificationAction } from './notificationPreference.ts'
import type { NotificationState } from './pushHandlers.ts'
import type { RunSummaryView } from './runDetail.ts'

export type AlertHost = {
    show(title: string, body: string, chat: string): void
    /** Whether this person wants notifications on this computer. */
    on(): boolean
    turn(on: boolean): Promise<void>
    /** Reports the chat of a notification that the person opened. */
    listen(open: (chat: string) => void): () => void
}

/** For an app that tells its person things while it is open, and leaves the choice to the desktop. */
export function alertsWhileOpen(show: AlertHost['show']): AlertHost {
    return { show, on: () => true, turn: async () => {}, listen: () => () => {} }
}

type Chat = Pick<Thread, 'id' | 'botId' | 'activeRunId' | 'attention'>
/** `run` is set when only that run can say whether it was stopped. */
export type Alert = { bot: string; chat: string; kind: keyof typeof words; run?: string }

let bound: AlertHost | undefined

export function bindAppAlerts(host: AlertHost) {
    bound = host
}

export function appAlerts(): AlertHost | undefined {
    return bound
}

/** The answer to a notification action on a computer that keeps the choice itself. */
export async function alertState(host: AlertHost, action: NotificationAction): Promise<NotificationState> {
    if (action !== 'notifications') await host.turn(action === 'enableNotifications')
    return { status: host.on() ? 'on' : 'off', problem: null }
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
        const about = { bot: chat.botId, chat: chat.id }
        if (now.waitingForYou) {
            if (old ? !old.waitingForYou : named.has(chat.id)) found.push({ ...about, kind: 'waiting' })
        } else if (now.failed) {
            if (old ? !old.failed : named.has(chat.id)) found.push({ ...about, kind: 'failed' })
        } else if (chat.activeRunId) continue
        else if (now.hasNew && (ended.has(chat.id) || (missed && old && !old.hasNew))) found.push({ ...about, kind: 'finished' })
        // The open chat can be marked as read before this list arrives.
        else if (chat.id === open && ended.has(chat.id) && last?.activeRunId) found.push({ ...about, kind: 'finished', run: last.activeRunId })
    }
    return found.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind))
}

/** Shows the first notice that is still true and whose bot the person did not mute. */
export async function sendAlert(request: Request, host: Pick<AlertHost, 'show' | 'on'>, alerts: readonly Alert[], bots: readonly Pick<Bot, 'id' | 'name'>[]) {
    if (!host.on()) return
    for (const alert of alerts) {
        if (alert.run) {
            const run = await request<RunSummaryView>('run', { run: alert.run }).catch(() => undefined)
            if (run?.status !== 'completed') continue
        }
        const setting = await request<BotNotifySetting>('botNotify', { bot: alert.bot }).catch(() => undefined)
        if (!setting?.notifies) continue
        const [verb, body] = words[alert.kind]
        return host.show(`${bots.find((bot) => bot.id === alert.bot)?.name ?? 'A bot'} ${verb}`, body, alert.chat)
    }
}

type AppStates = {
    currentState: string | null | undefined
    addEventListener(event: 'change', listener: (state: string) => void): { remove(): void }
}

/** Repeats a failed start while nobody can see it, and once more when the window opens. */
export function whileHidden<T>(app: AppStates, start: () => Promise<T>, done: (result: T) => void, first = 5_000, longest = 60_000) {
    let stopped = false
    let trying = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let wait = first
    function plan() {
        clearTimeout(timer)
        if (stopped || trying || app.currentState !== 'background') return
        timer = setTimeout(attempt, wait)
        wait = Math.min(longest, wait * 2)
    }
    async function attempt() {
        clearTimeout(timer)
        if (trying) return
        trying = true
        try {
            const result = await start()
            if (stopped) return
            stop()
            done(result)
        } catch {
            trying = false
            plan()
        }
    }
    function stop() {
        stopped = true
        clearTimeout(timer)
        observer.remove()
    }
    const observer = app.addEventListener('change', (state) => {
        if (state === 'active') void attempt()
        else plan()
    })
    plan()
    return stop
}
