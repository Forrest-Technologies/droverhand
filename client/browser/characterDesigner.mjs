// Browser proof for the shared app. The API round trip against PostgreSQL lives in test_bots_postgres.py.
import { reloadScreen, openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'

export async function checkCharacterDesigner(browser, origin, storageState, frontOffice = false) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, viewport: { width, height: 800 }, hasTouch: true, reducedMotion: 'reduce',
            })
            try {
                await exercise(await context.newPage(), origin, width, colorScheme, frontOffice)
            } finally {
                await context.close()
            }
        }
    }
}

async function exercise(page, origin, width, scheme, frontOffice) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const phone = width === 360
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => phone ? button(name).tap() : button(name).click()
    const key = name => button(name).press('Enter')
    const back = async () => { if (phone) await act('Back to profile') }
    const recipe = { family: 'fox', color: 'jade', expression: 'wink', tilt: 'right' }
    const avatar = page.getByRole('img', { name: 'Jade Fox, wink, tilt right' })
    async function capture(state) {
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button],input,textarea')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })), state + ' at ' + width)
        if (process.env.DROVER_CHARACTER_SHOTS) {
            await page.screenshot({ path: process.env.DROVER_CHARACTER_SHOTS + '/after-' + width + '-' + scheme + '-' + state + '.png' })
        }
    }

    const liveFace = phone !== frontOffice
    const connection = randomUUID()
    const bot = {
        id: randomUUID(), name: 'Sample Scout', handle: 'sample-scout', status: 'active',
        instructions: 'Check reports and summarize trail conditions. '.repeat(100),
        descriptionForBots: 'Checks trail conditions and reports closures.',
        avatar: { emoji: null, fileId: null, liveFace },
        talkingAvatarId: liveFace ? 'sample-scout' : null,
        modelConnectionId: connection, model: 'sample-planner',
        modelSettings: { webSearch: 'off' }, memorySettings: { compaction: 'summarization' }, sandboxPolicy: 'none', sandboxSettings: { network: 'off', allowedHosts: [] },
        sandboxSharedWith: [], buildLimits: {}, runLimits: { maxSteps: 20 }, depth: 0,
    }
    const writes = []
    const loading = Promise.withResolvers()
    let reads = 0
    const space = randomUUID()
    let originalSpace
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        originalSpace = session.spaces[0].id
        session.spaces[0].id = space
        await route.fulfill({ json: session })
    })
    await page.route('**/api/spaces/' + space + '/**', async route => {
        const url = route.request().url().replace(space, originalSpace)
        const request = route.request()
        const path = new URL(request.url()).pathname.split('/').slice(4).join('/')
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === 'bots') return reply([bot])
        if (path === 'threads' || /^threads\/[^/]+$/.test(path)) {
            const original = await (await route.fetch({ url })).json()
            const assign = thread => ({ ...thread, botId: bot.id, title: bot.name })
            return reply(Array.isArray(original) ? original.map(assign) : assign(original))
        }
        if (path === 'bot-defaults') return reply({ defaults: {
            memoryEnabled: false, memoryChangeable: true, sandboxChangeable: true, limitsChangeable: true,
        } })
        if (path === 'model-connections') return reply([
            { id: connection, name: 'Sample connection', kind: 'sample', status: 'ready', hasKey: false },
        ])
        if (path === 'approvals') return reply({ level: 'ask', inForce: 'ask', locked: false, available: ['ask'] })
        if (path.endsWith('/limits/options')) return reply({ maxSteps: 40 })
        if (path === 'files/rules') return reply({ maxFileBytes: 1048576 })
        if (path === 'bots/' + bot.id + '/definition') {
            if (request.method() === 'PUT') {
                const body = request.postDataJSON()
                writes.push(body)
                if (writes.length === 1) return reply({ title: 'Sample save refused. Try again.' }, 400)
                if (body.avatar) bot.avatar = body.avatar
            } else if (++reads === 1) {
                await loading.promise
                return reply({}, 503)
            }
            return reply(bot)
        }
        return route.continue({ url })
    })

    await page.goto(origin)
    await openMore(page)
    await act('Crew')
    await act('Edit ' + bot.name)
    await page.getByText(/Loading/).first().waitFor()
    await capture('loading')
    loading.resolve()
    await button('Try again').waitFor()
    await capture('failure')
    await key('Try again')
    const search = page.getByLabel('Find a setting')
    await search.waitFor()
    await capture('profile')
    await search.fill('nothing matches this')
    await button('Clear search').waitFor()
    await capture('empty')
    await act('Clear search')
    await key(/^Look,/)
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Look')
    await capture('original')
    await act('Picture')
    const picking = page.waitForEvent('filechooser')
    await act('Choose picture')
    const pictures = JSON.parse(await readFile(new URL('../assets/characters.json', import.meta.url)))
    await (await picking).setFiles({ name: 'sample.png', mimeType: 'image/png',
        buffer: Buffer.from(pictures[0].Rest.split(',')[1], 'base64') })
    await act('Revert look')
    await act('Symbol')
    await page.getByLabel('Custom symbol').fill('S')
    await key('Revert look')
    assert.equal(await button('Save').count(), 0)
    for (const family of ['Beacon', 'Orbit', 'Sprout', 'Fox']) {
        await act('Family, ' + family)
        assert.equal(await button('Family, ' + family).getAttribute('aria-pressed'), 'true')
    }
    await button('Color, Jade').press('Space')
    await act('Expression, Wink')
    await key('Head tilt, Right')
    await avatar.first().waitFor()
    await capture('look')
    await act('Sample expressions')
    await page.getByText('Talking', { exact: true }).waitFor()
    await key('Sample expressions')
    await act('Randomize')
    assert.equal(await button('Family, Fox').getAttribute('aria-pressed'), 'false')
    await key('Undo randomize')
    await avatar.first().waitFor()
    await back()
    await act(/^Instructions,/)
    await page.getByLabel('What should this bot do?').waitFor()
    await capture('long')
    await back()
    await act('Back to crew')
    await key('Keep editing')
    await act(/^Look,/)
    await avatar.first().waitFor()
    assert.equal(writes.length, 0)
    await act('Save')
    await page.getByRole('alert').waitFor()
    await capture('retry')
    await key('Save')
    await button('Edit ' + bot.name).waitFor()
    assert.deepEqual(writes.map(body => body.avatar.character), [recipe, recipe])
    assert.equal(writes[1].modelSettings, null)
    for (const body of writes) {
        assert.equal(body.simliFaceId, null)
        assert.equal(body.talkingAvatarId, null)
        assert.equal(body.avatar.liveFace, liveFace)
    }
    await avatar.first().waitFor()
    await capture('crew')
    await reloadScreen(page, origin, '/crew')
    await avatar.first().waitFor()
    await act('Chats')
    if (phone) await act(/^Sample Scout,/)
    await page.getByLabel('Message ' + bot.name).waitFor()
    if (frontOffice) {
        // Only the header and, on desktop, the rail repeat the chosen portrait in direct chats.
        const history = page.getByTestId('chat-history')
        await history.getByRole('button', { name: /^Message actions,/ }).first().waitFor()
        await avatar.nth(phone ? 0 : 1).waitFor()
        assert.equal(await avatar.count(), phone ? 1 : 2)
        assert.equal(await history.getByRole('img', { name: 'Jade Fox, wink, tilt right' }).count(), 0)
    } else {
        await avatar.nth(1).waitFor()
    }
    await capture('chat')
    if (phone) await act('Back to chats')
    await openMore(page)
    await act('Crew')
    await act('Edit ' + bot.name)
    await act(/^Look, Jade Fox/)
    assert.equal(await button('Expression, Wink').getAttribute('aria-pressed'), 'true')
    assert.equal(await button('Save').count(), 0)
    await act('Symbol')
    await page.getByLabel('Custom symbol').fill('S')
    await act('Character')
    await key('Use Jade Fox')
    await avatar.first().waitFor()
    assert.equal(await button('Save').count(), 0)
    await act('Use original drawing')
    await back()
    await act('Back to crew')
    await act('Discard changes')
    await button('Edit ' + bot.name).waitFor()
    assert.equal(writes.length, 2)
    assert.deepEqual(errors, [])
}
