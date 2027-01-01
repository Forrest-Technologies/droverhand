// From the root, after building the browser bundle, run node client/integration/duo-host.mjs --readme.
// Only the disposable integration host supplies the account, sample model and API session.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromiumPath, loadPlaywright, openMore } from '../../../client/browser/playwright.mjs'

export const lead = 'Sample captain'
export const instructions = 'Plan walks for the sample astronomy club. Give clear directions and a backup plan for rain.'
const plan = 'Plan a night walk for our club.'
const invite = 'Check the time and draft an invitation.'
const rain = 'What if it rains?'
const call = 'Call the visitor center and ask if the east gate stays open until 10 on Friday.'
export const alarm = 'Is there an alarm on my phone for the walk?'
const release = Promise.withResolvers()

export async function reply({ messages = [] }) {
    const text = JSON.stringify(messages.findLast(m => m.role === 'user')?.content)
    const steps = messages.slice(messages.findLastIndex(m => m.role === 'user') + 1).filter(m => m.role === 'tool')
    const use = (name, args) => ({ tool_calls: [{
        index: 0, id: 'sample-' + name + '-' + steps.length, type: 'function',
        function: { name, arguments: JSON.stringify(args) },
    }] })
    if (text?.includes(call)) {
        // A number reserved for fiction. Nobody approves the card, so nothing is dialed.
        return use('phone_call', {
            phone_number: '+12025550147', max_duration_minutes: 3,
            task: 'Ask whether the east gate stays open until 10 pm this Friday.',
            first_sentence: 'Hello, I have a question about the east gate on Friday evening.',
        })
    }
    if (text?.includes(alarm)) {
        if (steps.length === 0) return use('local_open', { app: 'Clock' })
        if (steps.length === 1) return use('local_look', {})
        return { content: 'No. The Clock app has two alarms, 8:30 am and 9:00 am, and both are off.' }
    }
    if (text?.includes(rain)) {
        await release.promise
        return { content: 'Meet inside the visitor center for a map of the night sky.' }
    }
    if (text?.includes(invite)) {
        if (messages.at(-1)?.role === 'user') {
            return { tool_calls: [{
                index: 0, id: 'sample-clock', type: 'function',
                function: { name: 'time_now', arguments: '{}' },
            }] }
        }
        return { content: '**Catch the stars over the river**\n\nJoin us at the east gate on Friday at 8 pm. Bring a warm layer and a red flashlight. We’ll be back by 10.' }
    }
    if (text?.includes(plan)) {
        return { content: '**Sample night walk**\n\n1. Meet at the east gate at 8 pm.\n2. Take the river path to the bridge.\n3. Watch for meteors.' }
    }
    return { content: 'Sample reply' }
}

export async function capture({ origin, email, password, request, scope, bot, connection, model, hold, sql }) {
    async function add(name, parent, instructions) {
        const made = await request('makeBot', { ...scope, key: await request('newBot', scope),
            name, parent, instructions, connection, model })
        return made.summary.id
    }
    async function allow(id, grant, names) {
        const tools = await request('tools', { ...scope, bot: id })
        for (const name of names) {
            const { toolId } = tools.find(tool => tool.name === name)
            await request('grant', { ...scope, bot: id, tool: toolId, grant })
        }
    }
    const scout = await add('Sample scout', bot, 'Find walking routes for the sample club.')
    await add('Sample writer', bot, 'Draft invitations for the sample club.')
    await add('Sample reviewer', scout, 'Check the route and suggest a backup plan.')
    const { id: thread } = await request('open', { ...scope, bot })
    for (const [i, text] of [plan, invite].entries()) {
        const { run } = await request('send', { ...scope, thread, text })
        const final = await request('watch', { ...scope, run, subscription: i + 1 }, () => {})
        assert.equal(final.status, 'completed')
    }
    await request('connectPhoneConnection', { ...scope, kind: 'bland', apiKey: 'sample-key' })
    await sql("UPDATE phone_connections SET status = 'ready', tested_at = now()")
    // A bot can only have a tool that the bot above it has.
    for (const id of [bot, scout]) await allow(id, 'ask', ['phone.call', 'phone.status', 'phone.transcript'])
    const { id: callThread } = await request('open', { ...scope, bot: scout })
    await request('send', { ...scope, thread: callThread, text: call })
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        const shots = new Map()
        const views = []
        for (const width of [1280, 360]) for (const colorScheme of ['dark', 'light']) {
            const phone = width === 360
            const page = await browser.newPage({
                viewport: { width, height: phone ? 932 : 900 }, hasTouch: phone,
                reducedMotion: 'reduce', colorScheme, serviceWorkers: 'block',
            })
            page.setDefaultTimeout(10000)
            const button = name => page.getByRole('button', { name, exact: true })
            const act = name => {
                if (phone) return button(name).tap()
                return colorScheme === 'dark' ? button(name).click() : button(name).press('Enter')
            }
            const shot = async name => {
                await page.evaluate(() => document.fonts.ready)
                await page.mouse.move(0, 0)
                assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
                const file = name + '-' + width + '-' + colorScheme + '.png'
                shots.set(file, await page.screenshot())
                console.log(file)
            }
            await page.goto(origin + '/chats/' + thread)
            await page.getByLabel('Email address').fill(email)
            await page.getByLabel('Password').fill(password)
            await button('Sign in').press('Enter')
            await page.getByTestId('chat-history').getByText('Catch the stars over the river').waitFor()
            if (phone) await act('Back to chats')
            await openMore(page, !phone && colorScheme === 'light')
            await act('Crew')
            await button('Edit Sample reviewer').waitFor()
            await shot('crew')
            await act('Edit ' + lead)
            await page.getByRole('button', { name: /^Team and availability/ }).waitFor()
            await shot('bot-editor')
            await act('Back to crew')
            await act('Tools for ' + lead)
            await act('Built in')
            await page.getByText('All tools', { exact: true }).waitFor()
            await button('Make a bot').waitFor()
            await shot('tool-grants')
            await page.goto(origin + '/chats/' + callThread)
            await page.getByText('+12025550147').first().waitFor()
            await shot('phone-call')
            views.push({ page, button, shot })
        }
        const { run } = await request('send', { ...scope, thread, text: rain })
        for (const { page, button, shot } of views) {
            await page.goto(origin + '/chats/' + thread)
            await page.getByTestId('chat-history').getByText('time_now', { exact: true }).waitFor()
            await page.getByText(rain, { exact: true }).first().waitFor()
            await button('Stop').waitFor()
            await shot('conversation')
        }
        release.resolve()
        const final = await request('watch', { ...scope, run, subscription: 3 }, () => {})
        assert.equal(final.status, 'completed')
        assert.equal(shots.size, 20)
        for (const [file, png] of shots) await writeFile(new URL(file, import.meta.url), png)
        if (hold) {
            await allow(bot, 'allow', ['local.open', 'local.look', 'local.windows'])
        }
    } finally {
        release.resolve()
        await browser.close()
    }
}
