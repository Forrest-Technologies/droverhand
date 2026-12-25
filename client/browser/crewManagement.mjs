import { openMore } from './playwright.mjs'
import { checkToolAccess } from './toolAccess.mjs'
// Loopback proof for Crew, including real file picker, download and staged portrait upload.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { buildSyntheticWav, generateSyntheticPcmChunks } from './voice.mjs'

const characters = JSON.parse(await readFile(new URL('../assets/characters.json', import.meta.url)))
const options = characters.slice(0, 2).map((character, index) => ({
    name: 'Option ' + (index + 1) + ' of 2', mediaType: 'image/png',
    data: character.Rest.split(',')[1], note: null,
}))

export async function checkCrewManagement(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            try {
                await checkCrew(await context.newPage(), origin, width)
            } finally {
                await context.close()
            }
        }
    }
}

async function checkCrew(page, origin, width) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const dialog = page.getByRole('dialog')
    const use = locator => width === 360 ? locator.tap() : locator.press('Enter')
    const act = name => use(button(name))
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    async function fit(words) {
        await page.getByText(words).first().waitFor()
        assert.ok(await page.evaluate(() => {
            const root = document.querySelector('[role=dialog]') ?? document.body
            return root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button],[role=switch],input,textarea')]
                .every(node => {
                    const box = node.getBoundingClientRect()
                    return !box.width || (box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
                })
        }), 'Controls should fit at ' + width + ' for ' + words)
    }
    const space = randomUUID()
    const connection = randomUUID()
    const picture = randomUUID()
    const bot = {
        id: randomUUID(), name: 'Sample Scout', handle: 'sample-scout', status: 'active',
        instructions: 'Report changes in the trail conditions.', descriptionForBots: 'Checks trail reports',
        modelConnectionId: connection, model: 'sample-planner', avatar: { liveFace: false },
        modelSettings: { webSearch: 'off' }, memorySettings: { compaction: 'summarization' },
        sandboxPolicy: 'none', sandboxSettings: { network: 'off', allowedHosts: [] }, sandboxSharedWith: [],
        depth: 0, buildLimits: {}, runLimits: { maxSteps: 20 },
    }
    const file = {
        version: 1, name: 'Sample Archivist', description: 'Organizes trail reports for the team.',
        instructions: 'Index each report.\u202e\n' + 'Keep the original date and source. '.repeat(16),
        suggestedModel: bot.model,
    }
    const exported = {
        ...file, name: bot.name, instructions: bot.instructions, description: bot.descriptionForBots,
    }
    const imported = {
        ...bot, id: randomUUID(), status: 'paused', name: file.name, handle: 'sample-archivist',
        descriptionForBots: file.description, instructions: file.instructions,
    }
    const bots = [bot]
    const notify = [], imports = [], generates = [], uploads = [], writes = [], registrations = []
    const loading = Promise.withResolvers()
    const cancelled = Promise.withResolvers()
    let role = width === 360 ? 'admin' : 'owner'
    let originalSpace
    let previews = 0, offers = 0, exports = 0, reads = 0
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        originalSpace = session.spaces[0].id
        Object.assign(session.spaces[0], { role, id: space })
        await route.fulfill({ json: session })
    })
    page.on('request', request => {
        if (/push|registrations/.test(new URL(request.url()).pathname)) registrations.push(request.url())
    })
    await page.route('**/api/spaces/' + space + '/**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname.split('/' + space)[1]
        const reply = (json, status = 200) => route.fulfill({ json, status })
        const target = '/bots/' + bot.id
        if (path === '/bots') return reply(bots)
        if (path === '/threads') return reply([])
        if (path === '/files/rules') return reply({ maxFileBytes: 1048576 })
        if (path === '/files/' + picture) {
            return route.fulfill({ contentType: 'image/png', body: Buffer.from(options[1].data, 'base64') })
        }
        if (path === '/bot-defaults') return reply({ defaults: {
            memoryEnabled: false, memoryChangeable: true, sandboxChangeable: true, limitsChangeable: true,
        } })
        if (path === '/model-connections') return reply([
            { id: connection, name: 'Sample connection', status: 'ready', kind: 'sample', hasKey: false },
        ])
        if (path === '/approvals') return reply({ level: 'ask', inForce: 'ask', locked: false, available: ['ask'] })
        if (path.endsWith('/limits/options')) return reply({ maxSteps: 40 })
        if (path === target + '/notify') {
            if (request.method() === 'GET') {
                if (++reads === 1) await loading.promise
                return reply({ notifies: notify.length < 2 })
            }
            notify.push(request.postDataJSON())
            if (notify.length === 1) return reply({}, 503)
            return reply({ notifies: false })
        }
        if (path === '/bots/import/preview') {
            assert.deepEqual(request.postDataJSON(), { file: JSON.stringify(file) })
            const available = ++previews > 1
            return reply({
                name: file.name, description: file.description,
                instructions: file.instructions.replace('\u202e', '[U+202E]'), hiddenCharacters: 1,
                modelConnection: available ? 'Sample connection' : null,
                model: available ? 'sample-planner-'.repeat(12) : null,
            })
        }
        if (path === '/bots/import') {
            imports.push(request.postDataJSON())
            if (imports.length === 1) return reply({ title: 'Sample import failed.' }, 503)
            bots.push(imported)
            return reply(imported, 201)
        }
        if (path === target + '/export') return ++exports === 1 ? reply({}, 403) : reply(exported)
        if (path === '/bots/' + imported.id + '/definition') return reply(imported)
        if (path === target + '/definition') {
            if (request.method() === 'PUT') {
                writes.push(request.postDataJSON())
                bot.avatar.fileId = picture
            }
            return reply(bot)
        }
        if (path === target + '/look/options') {
            if (++offers === 1) return reply({}, 403)
            return reply({
                generationAllowed: offers > 2, hasImageModel: offers > 3, maxOptions: 2, maxFileBytes: 1048576,
                imageModels: offers <= 3 ? [] : ['Sample studio', 'Sample illustrator'].map(displayName => ({
                    connectionId: connection, connectionName: 'Sample connection '.repeat(8),
                    model: displayName.toLowerCase(), displayName, keepsPicture: false,
                })),
            })
        }
        if (path === target + '/look/generate') {
            generates.push(request.postDataJSON())
            if (generates.length === 1) await cancelled.promise
            else if (generates.length === 2) return reply({ title: 'Sample picture refused.' }, 400)
            return reply({ options })
        }
        if (path === target + '/look/picture') {
            uploads.push(request.postDataBuffer())
            return reply({ id: picture }, 201)
        }
        return route.continue({ url: request.url().replace(space, originalSpace) })
    })
    async function pick(name, content = JSON.stringify(file)) {
        const picking = page.waitForEvent('filechooser')
        await act(name)
        await (await picking).setFiles({ name: 'sample.bot.json', mimeType: 'application/json', buffer: Buffer.from(content) })
    }
    async function section(name) {
        await act(new RegExp('^' + name + ','))
        // BotProfile transfers focus on the next frame. Wait for it before sending another key.
        if (width !== 360) await page.waitForFunction(
            title => document.activeElement?.getAttribute('aria-label') === title, name,
        )
    }
    async function open() {
        await page.goto(origin)
        await openMore(page)
        await act('Crew')
        await button('Notifications for ' + bot.name).waitFor()
    }
    await open()
    await fit('Sample Scout')
    await checkToolAccess(page, space, bot, { act, alternate, button, dialog, fit })
    await act('Notifications for ' + bot.name)
    await fit('Checking your preference…')
    loading.resolve()
    const toggle = dialog.getByRole('switch', { name: 'Notify me' })
    await use(toggle)
    await fit('Couldn’t confirm the change')
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.startsWith('Couldn’t confirm the change'))
    assert.equal(await toggle.count(), 0)
    await alternate('Reload setting')
    await use(toggle)
    await fit('Muted')
    assert.deepEqual(notify, [{ notifies: false }, { notifies: false }])
    await page.keyboard.press('Escape')
    await act('Import bot')
    await pick('Choose bot file', 'bad file')
    await dialog.getByRole('alert').waitFor()
    assert.equal(previews, 0)
    await pick('Choose bot file')
    await fit('Connect a model in')
    assert.equal(await button('Import paused bot').count(), 0)
    await pick('Choose another file')
    await fit('1 hidden character')
    await dialog.getByText('Index each report.[U+202E]').waitFor()
    assert.equal(imports.length, 0)
    await page.keyboard.press('Escape')
    assert.equal(imports.length, 0)
    await alternate('Import bot')
    await pick('Choose bot file')
    await alternate('Import paused bot')
    await fit('Check Crew before importing again.')
    assert.equal(await button('Import paused bot').count(), 0)
    await pick('Choose bot file')
    await act('Import paused bot')
    await fit('This bot was imported paused.')
    await button('Team and availability, Paused').waitFor()
    assert.deepEqual(imports, Array(2).fill({ file: JSON.stringify(file) }))
    await act('Back to crew')
    await button('Edit ' + file.name).waitFor()
    await act('Edit ' + bot.name)
    await section('Team and availability')
    await act('Export bot')
    await fit('Only owners and admins of this space can export bots.')
    const download = page.waitForEvent('download')
    await alternate('Export bot')
    const saved = await download
    assert.equal(saved.suggestedFilename(), bot.handle + '.bot.json')
    assert.deepEqual(JSON.parse(await readFile(await saved.path())), exported)
    if (width === 360) await act('Back to profile')
    await section('Look')
    await act('Picture')
    await act('Generate a picture')
    await fit('Only owners and admins of this space can generate bot pictures.')
    await act('Try again')
    await fit('Picture generation is turned off')
    await page.keyboard.press('Escape')
    await act('Generate a picture')
    await fit('Connect an image model')
    await act('Close generate a picture')
    await act('Generate a picture')
    await fit('Transparent background')
    assert.ok(await button('Generate pictures').isDisabled())
    assert.ok(await button('More pictures').isDisabled())
    await act('Fewer pictures')
    assert.ok(await button('Fewer pictures').isDisabled())
    const prompt = page.getByLabel('Picture description')
    await prompt.fill('Sample trail guide')
    assert.equal(generates.length, 0)
    const sent = page.waitForRequest('**/look/generate')
    await act('Generate pictures')
    await sent
    await fit('Generating pictures…')
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    cancelled.resolve()
    assert.equal(await button('Save').count(), 0)
    await act('Generate a picture')
    await prompt.fill('Sample park ranger')
    await act(/^Image model, Sample illustrator,/)
    await use(dialog.getByRole('switch', { name: 'Transparent background' }))
    await act('Generate pictures')
    await fit('Sample picture refused.')
    assert.equal(await prompt.inputValue(), 'Sample park ranger')
    await alternate('Generate pictures')
    await fit('Use picture 2')
    assert.deepEqual(generates.at(-1), {
        description: 'Sample park ranger', count: 2, connectionId: connection,
        model: 'sample illustrator', transparentBackground: true,
    })
    await act('Edit description')
    assert.equal(await prompt.inputValue(), 'Sample park ranger')
    assert.equal(generates.length, 3)
    await act('Generate pictures')
    await act('Use picture 2')
    await button('Revert look').waitFor()
    assert.equal(uploads.length + writes.length, 0)
    await act('Save')
    await button('Import bot').waitFor()
    assert.deepEqual(uploads, [Buffer.from(options[1].data, 'base64')])
    assert.deepEqual(writes.map(body => body.avatar.fileId), [picture])
    await checkBotVoice(page, bot, { act, alternate, button, fit, section })
    assert.equal(writes.length, 1, 'Samples must not save the bot')
    role = 'member'
    await open()
    assert.equal(await button('Import bot').count(), 0)
    assert.equal(await button('Edit ' + bot.name).count(), 0)
    await alternate('Notifications for ' + bot.name)
    await fit('Muted')
    await act('Close bot notifications')
    assert.deepEqual(registrations, [])
    assert.deepEqual(errors, [])
}

async function checkBotVoice(page, bot, { act, alternate, button, fit, section }) {
    const source = {
        connectionId: bot.modelConnectionId, connectionName: 'Sample studio', model: 'sample-reader-'.repeat(10),
        isServer: false, isPrivateAddress: false,
    }
    const live = { ...source, model: 'sample-live' }
    const loading = Promise.withResolvers()
    await page.route('**/voice/options', async route => {
        await loading.promise
        await route.fulfill({ json: {
            listen: { sources: [] },
            speak: { sources: [source], selected: { ...source, automatic: true } },
            live: { sources: [live] }, limits: { maxReadAloudCharacters: 1000 },
        } })
    })
    await page.route('**/voice/voices?*', route => route.fulfill({ json: [{ id: 'warm', name: 'Warm' }] }))
    await page.route('**/voice/speak', route => route.fulfill({
        contentType: 'audio/wav', body: buildSyntheticWav({ durationMs: 5000 }),
    }))
    let refused = true
    await page.route('**/voice/live-sample', route => {
        if (refused) return route.fulfill({ status: 429, json: {} })
        return route.fulfill({ contentType: 'audio/pcm', body: Buffer.concat(generateSyntheticPcmChunks()) })
    })
    async function play(path, press, status = 200) {
        const response = page.waitForResponse('**/voice/' + path)
        await press('Play a sample')
        const result = await response
        assert.equal(result.status(), status)
        return result.request().postDataJSON()
    }
    const inspect = async label => {
        const dir = process.env.DROVER_SPEECH_SCREENSHOTS
        if (!dir) return
        const scheme = await page.evaluate(() => matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
        await page.screenshot({ path: `${dir}/bot-${label}-${page.viewportSize().width}-${scheme}.png` })
    }
    await act('Edit ' + bot.name)
    await section('Voice')
    await fit('Loading choices…')
    assert.equal(await button('Play a sample').count(), 0)
    await inspect('loading')
    loading.resolve()
    await act(/^Live calls,/)
    await fit('Use space default')
    assert.equal(await button('Play a sample').count(), 0)
    await inspect('empty')
    await act(/^Read aloud,/)
    const text = { text: 'This is how I sound.', format: 'mp3' }
    assert.deepEqual(await play('speak', act), text)
    await button('Stop sample').waitFor()
    await alternate(/^Speech model, Sample studio,/)
    await button('Voice, Warm').waitFor()
    await button('Play a sample').waitFor()
    await act('Voice, Warm')
    const choice = { connectionId: source.connectionId, model: source.model, voice: 'warm' }
    assert.deepEqual(await play('speak', alternate), { ...choice, ...text })
    await fit('Stop sample')
    await inspect('playing')
    await act('Voice, Model default')
    await fit('Play a sample')
    await act(/^Live calls,/)
    await act('Speech model, Sample studio, sample-live')
    await act('Voice, Warm')
    const call = { ...choice, model: live.model }
    assert.deepEqual(await play('live-sample', act, 429), call)
    await fit('The speech provider is limiting requests.')
    await inspect('error')
    refused = false
    assert.deepEqual(await play('live-sample', alternate), call)
    await act('Stop sample')
    await fit('Play a sample')
    assert.equal(await page.getByText(/limiting requests/).count(), 0)
}
