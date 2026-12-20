// Notification choices for the #1854 smoke: one person's mute of one bot, read back by another
// session of the same account. This is a stored preference only. Nothing here registers a device
// for push or sends a notification.
import { createApiTransport } from '../src/actions.ts'
import { memoryStore } from '../src/session.ts'

const missingBot = '00000000-0000-4000-8000-000000000004'

export async function exerciseBotNotify({ origin, account, bot, sibling, check, refuse, fetch: send = fetch }) {
    const paths = []
    const signIn = async () => {
        const request = createApiTransport({
            mode: 'device',
            store: memoryStore(),
            fetch: (url, init) => {
                paths.push(new URL(url).pathname)
                return send(url, init)
            },
        })
        const person = await request('login', { address: origin, ...account })
        const scope = { account: person.account, space: person.spaces[0].id }
        return (action, args) => request(action, { ...scope, ...args })
    }
    const reads = async (session, id, notifies, step) => {
        const setting = await session('botNotify', { bot: id })
        check(setting.notifies === notifies, step, notifies, setting.notifies)
    }
    const saves = async (session, id, notifies, step) => {
        const setting = await session('setBotNotify', { bot: id, notifies })
        check(setting.notifies === notifies, step, notifies, setting.notifies)
    }

    const first = await signIn()
    const second = await signIn()
    await reads(first, bot, true, 'bot notifies by default')
    await reads(first, sibling, true, 'sibling bot notifies by default')
    await saves(first, bot, false, 'bot muted')
    await reads(second, bot, false, 'second session reads the mute')
    await reads(second, sibling, true, 'mute left the sibling bot on')
    await saves(second, sibling, false, 'sibling bot muted')
    await saves(second, bot, true, 'second session unmuted the bot')
    await reads(first, bot, true, 'first session reads the unmute')
    await reads(first, sibling, false, 'unmute left the sibling bot muted')
    await saves(first, sibling, true, 'sibling bot unmuted')

    await refuse(first('botNotify', { bot: missingBot }), 'missing bot notification read refused', { status: 404 })
    await refuse(
        first('setBotNotify', { bot: missingBot, notifies: false }),
        'missing bot notification change refused',
        { status: 404 },
    )
    await reads(second, bot, true, 'missing bot left the bot on')
    await reads(second, sibling, true, 'missing bot left the sibling bot on')

    check(paths.every((path) => !path.startsWith('/api/push')), 'no push route requested', true)
    await first('logout')
    await second('logout')
}
