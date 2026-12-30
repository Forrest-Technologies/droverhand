// From the root, after building the browser bundle, run node client/integration/duo-host.mjs --exchanges.
// Only the disposable integration host supplies the account, sample model and API session.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { chromiumPath, loadPlaywright } from '../browser/playwright.mjs'

const proof = process.env.DROVER_PROOF_DIR
if (!proof) throw new Error('Choose a directory for sample captures with DROVER_PROOF_DIR.')
await mkdir(proof, { recursive: true })

export const lead = 'Sample captain'
export const instructions = 'Plan night walks for the sample astronomy club.'
const scoutName = 'Sample scout'
const reviewerName = 'Sample reviewer'
const plan = 'Plan a night walk for our club.'
const question = 'Which trail is open after sunset?'
const follow = 'Check the closing time at the east gate.'
const hours = 'The east gate closes at 10 pm.'
const trail = 'The river path stays open until 10 pm.'
const long = 'Check the route for a large group.\n' +
    'Start at the bridge.\nStay on the marked path.\nTurn at the clearing.\nWait by the gate.\nCount everyone before returning.'
const release = Promise.withResolvers()
const resume = Promise.withResolvers()
const blocked = Promise.withResolvers()
const refused = 'Are there any storm warnings?'
const interrupted = 'Check for a late bus.'
const parking = 'Count the accessible parking spaces.'
const supplies = 'Check the spare flashlights.'
const holdParking = Promise.withResolvers()
const counting = Promise.withResolvers()
let scout, reviewer
export async function reply({ messages }) {
    const text = JSON.stringify(messages.findLast(m => m.role === 'user')?.content)
    const call = (id, name, bot_id, task) => ({ tool_calls: [{ index: 0, id, type: 'function',
        function: { name, arguments: JSON.stringify({ bot_id, task }) } }] })
    if (messages.at(-1)?.role === 'user') {
        if (text.includes('Check parking.')) return call('parking', 'delegate', scout, parking)
        if (text.includes('Check supplies.')) return call('supplies', 'message_bot', scout, supplies)
        if (text.includes('Check conditions.')) return call('weather', 'delegate', scout, refused)
        if (text.includes('Check transport.')) return call('transport', 'delegate', scout, interrupted)
        if (text.includes(plan)) return call('route', 'delegate', scout, question)
        if (text.includes(question)) return call('gate', 'message_bot', reviewer, follow)
        if (text.includes('Can everyone join?')) return call('group', 'delegate', scout, long)
    }
    if (text.includes(parking)) {
        counting.resolve()
        await holdParking.promise
        return { content: 'Two spaces are available.' }
    }
    if (text.includes(supplies)) return { content: 'All the lights work.' }
    if (text.includes(refused)) throw new Error('Sample model unavailable')
    if (text.includes(interrupted)) {
        blocked.resolve()
        await resume.promise
        return { content: 'Late sample response' }
    }
    if (text.includes(follow)) {
        await release.promise
        return { content: hours }
    }
    if (text.includes(question)) return { content: trail }
    if (text.includes('large group')) return { content: 'There is room at the clearing.' }
    return { content: 'Meet at the river at 8 pm.' }
}

async function within(promise, failure) {
    let timer
    try {
        await Promise.race([promise, new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error(failure)), 15000)
        })])
    } finally {
        clearTimeout(timer)
    }
}

export async function capture({ origin, email, password, request, scope, bot, connection, model }) {
    async function add(name, parent, instructions) {
        const made = await request('makeBot', { ...scope, key: await request('newBot', scope),
            name, parent, instructions, connection, model })
        return made.summary.id
    }
    scout = await add(scoutName, bot, 'Find walking routes.')
    reviewer = await add(reviewerName, scout, 'Check park hours.')
    for (const [id, name] of [[bot, 'delegate'], [scout, 'message_bot'], [reviewer, 'message_bot']]) {
        const reviewed = (await request('tools', { ...scope, bot: id })).find(t => t.name === name)
        if (reviewed.grant !== 'allow')
            await request('grant', { ...scope, bot: id, tool: reviewed.toolId, grant: 'allow', reviewed })
    }
    for (const name of ['Weather', 'Volunteers', 'Parking', 'Supplies', 'Maps', 'Invitations', 'First aid', 'Rain plan'])
        await request('create', { ...scope, bot, name })
    const threads = []
    for (const id of [bot, scout, reviewer]) threads.push((await request('open', { ...scope, bot: id })).id)
    const thread = threads[0]
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    const disconnect = Promise.withResolvers()
    try {
        const views = []
        let initialFeed = false
        const missed = Promise.withResolvers()
        const reconnected = Promise.withResolvers()
        for (const width of [360, 1280]) for (const colorScheme of ['dark', 'light']) {
            const phone = width === 360
            const page = await browser.newPage({
                viewport: { width, height: 900 }, hasTouch: phone, reducedMotion: 'reduce',
                colorScheme, serviceWorkers: 'block',
            })
            page.setDefaultTimeout(12000)
            const button = name => page.getByRole('button', { name }).first()
            const act = name => phone ? button(name).tap() :
                colorScheme === 'light' ? button(name).press('Enter') : button(name).click()
            const history = page.getByTestId('chat-history')
            const see = text => history.getByText(text, { exact: true }).first().waitFor()
            async function shot(name, labels = []) {
                await page.evaluate(() => document.fonts.ready)
                await page.mouse.move(0, 0)
                assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
                for (const [i, label] of labels.entries()) {
                    await page.getByText(label, { exact: true }).first().evaluate((node, number) => {
                        const rect = node.getBoundingClientRect()
                        const mark = document.createElement('span')
                        mark.className = 'sample-annotation'
                        mark.textContent = number
                        mark.style.cssText = 'position:fixed;z-index:99999;background:#ffe795;color:#202024;' +
                            'border-radius:50%;text-align:center;width:15px;font:bold 11px/15px system-ui;' +
                            'top:' + (rect.top + 2) + 'px;left:' + Math.max(0, rect.left - 16) + 'px'
                        document.body.append(mark)
                    }, String(i + 1))
                }
                const file = name + '-' + width + '-' + colorScheme + '.png'
                await page.screenshot({ path: join(proof, file) })
                await page.locator('.sample-annotation').evaluateAll(nodes => nodes.forEach(n => n.remove()))
                console.log(file)
            }
            const go = i => page.goto(origin + '/chats/' + threads[i])
            const i = [0, 1, 2, 1][views.length]
            // One viewer misses the terminal signals. Closing this first feed must force a history read.
            if (views.length === 3) await page.route('**/stream', async route => {
                if (initialFeed) {
                    reconnected.resolve()
                    return route.continue()
                }
                initialFeed = true
                missed.resolve()
                await disconnect.promise
                await route.fulfill({ contentType: 'text/event-stream', body: ': disconnected\n\n' })
            })
            await go(i)
            await page.getByLabel('Email address').fill(email)
            await page.getByLabel('Password').fill(password)
            await button('Sign in').press('Enter')
            await page.getByLabel('Message ' + [lead, scoutName, reviewerName][i]).first().waitFor()
            await shot('empty')
            if (phone && !views.length) {
                await act('Back to chats')
                await page.getByText('Rain plan', { exact: true }).waitFor()
                const roster = await page.locator('body').innerText()
                for (const name of [lead, scoutName, reviewerName])
                    assert.ok(roster.includes(name) && roster.indexOf(name) < roster.indexOf('Side chats'))
                await shot('roster', ['Bots', 'Side chats'])
                await page.getByText(lead, { exact: true }).first().tap()
            }
            views.push({ page, history, act, button, go, see, shot, i })
        }
        const send = text => request('send', { ...scope, thread, text })
        const finish = async run => {
            const end = await request('watch', { ...scope, run, subscription: 1 }, () => {})
            assert.equal(end.status, 'completed')
        }
        await within(missed.promise, 'The first feed did not open.')
        const { run } = await send(plan)
        for (const { see, i, shot } of views.slice(0, 3)) {
            await see(i === 0 ? question : follow)
            if (i === 1) await shot('working', [lead + ' asked', 'Asked ' + reviewerName])
        }
        await views[1].page.reload()
        await views[1].see(follow)
        release.resolve()
        await finish(run)
        disconnect.resolve()
        await views[3].see(trail)
        await within(reconnected.promise, 'The feed did not reconnect.')
        for (const { history, act, go, see, shot, i, page } of views) {
            await see(i === 2 ? hours : trail)
            if (i === 0) await see('Meet at the river at 8 pm.')
            for (const [id, name, labels, words, absent] of [
                [0, 'caller', ['Asked ' + scoutName, scoutName + ' replied'], [question, trail], follow],
                [1, 'middle', [lead + ' asked', 'Asked ' + reviewerName, reviewerName + ' replied', 'Replied to ' + lead],
                    [question, follow, hours, trail], plan],
                [2, 'recipient', [scoutName + ' asked', 'Replied to ' + scoutName], [follow, hours], question],
            ]) {
                await go(id)
                await see(labels.at(-1))
                await see(words.at(-1))
                const content = await history.innerText()
                let previous = -1
                for (const word of labels) {
                    assert.ok(content.indexOf(word) > previous, content)
                    previous = content.indexOf(word)
                }
                for (const word of [...words, ...labels]) assert.equal(content.split(word).length, 2, content)
                assert.ok(!content.includes(absent), content)
                await shot(name, labels)
                if (id === 0) {
                    const retry = Promise.withResolvers()
                    await page.route('**/messages/page?limit=50', async route => {
                        await retry.promise
                        await route.fulfill({ status: 400, json: {} })
                    }, { times: 1 })
                    await act('Open delegated work')
                    await page.getByText('Loading delegated work…', { exact: true }).waitFor()
                    await shot('loading')
                    retry.resolve()
                    await page.getByText('Couldn’t open the work. Try again.', { exact: true }).waitFor()
                    await shot('retry')
                    await act('Reload delegated work')
                    await page.getByText('Read only', { exact: true }).waitFor()
                    await page.getByText('Task', { exact: true }).first().waitFor()
                    await act('Close delegated work')
                    if (page.viewportSize().width === 1280)
                        await page.locator('[aria-label^="Open delegated work"]:focus').waitFor()
                }
            }
        }
        await finish((await send('Can everyone join?')).run)
        for (const { go, act, button, shot } of views) {
            await go(0)
            await act('Show more of Asked')
            assert.equal(await button('Show less of Asked').getAttribute('aria-expanded'), 'true')
            await shot('expanded', ['Show less', 'There is room at the clearing.'])
            await act('Show less of Asked')
        }
        // Exercise the existing server's unprojected response, including the original plain fallback.
        const legacy = views[3]
        const unprojected = '**/messages/page?*'
        await legacy.page.route(unprojected, route => {
            const url = new URL(route.request().url())
            url.searchParams.delete('exchanges')
            return route.continue({ url: url.href })
        })
        await legacy.go(2)
        await legacy.act('Show details for ' + scoutName + ' asked')
        await legacy.see(follow)
        await legacy.see(hours)
        await legacy.shot('historical', ['Task', 'Answer'])
        await legacy.page.unroute(unprojected)

        await finish((await send('Check conditions.')).run)
        const stopped = await send('Check transport.')
        await within(blocked.promise, 'The child did not start.')
        await request('stop', { ...scope, run: stopped.run })
        resume.resolve()
        const end = await request('watch', { ...scope, run: stopped.run, subscription: 2 }, () => {})
        assert.equal(end.status, 'cancelled')
        for (const { go, see, history, shot } of views) {
            await go(1)
            const failures = ['Couldn’t reply to ' + lead, 'Stopped work for ' + lead]
            for (const word of [refused, interrupted, ...failures]) await see(word)
            const content = await history.innerText()
            assert.ok(!content.includes('Late sample response'))
            assert.ok(!content.includes('Sample model unavailable'))
            await shot('outcomes', failures)
        }
        // Hold the first request while another root run asks the same bot and gets its answer.
        const first = await send('Check parking.')
        await within(counting.promise, 'The child did not start.')
        const second = await request('send', { ...scope, thread: threads[2], text: 'Check supplies.' })
        await within(finish(second.run), 'The second request did not finish while the first was open.')
        await views[1].see('All the lights work.')
        holdParking.resolve()
        await finish(first.run)
        for (const { see, history, shot } of views) {
            await see('Two spaces are available.')
            const content = await history.innerText()
            const order = [parking, supplies, 'All the lights work.', 'Two spaces are available.']
            for (const [i, word] of order.entries()) {
                assert.equal(content.split(word).length, 2, content)
                if (i > 0) assert.ok(content.indexOf(word) > content.indexOf(order[i - 1]), content)
            }
            await shot('parallel', order)
        }
    } finally {
        disconnect.resolve()
        holdParking.resolve()
        resume.resolve()
        release.resolve()
        await browser.close()
    }
}
