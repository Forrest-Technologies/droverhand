// Notifications that an open app shows itself, for a system without a push channel.
// They name the bot and never what it wrote, because they can appear over a shared screen.

import type { Bot, Signal, Thread } from './client.ts'

export type ShowAlert = (title: string, body: string) => void

let show: ShowAlert | undefined

export function bindAppAlerts(host: ShowAlert) {
    show = host
}

export function appAlerts(): ShowAlert | undefined {
    return show
}

const words = {
    'approval.waiting': ['needs your approval', 'Open DroverHand to answer.'],
    'run.finished': ['finished', 'Open DroverHand to read the reply.'],
} as const

/** One notice for a burst of signals. A waiting approval matters more than a finished run. */
export function alertFor(
    signals: readonly Signal[],
    threads: readonly Pick<Thread, 'id' | 'botId'>[],
    bots: readonly Pick<Bot, 'id' | 'name'>[],
): [title: string, body: string] | undefined {
    for (const kind of ['approval.waiting', 'run.finished'] as const) {
        const signal = [...signals].reverse().find((item) => item.kind === kind)
        if (!signal) continue
        const thread = threads.find((item) => item.id === signal.threadId)
        const name = bots.find((bot) => bot.id === thread?.botId)?.name ?? 'A bot'
        return [`${name} ${words[kind][0]}`, words[kind][1]]
    }
    return undefined
}
