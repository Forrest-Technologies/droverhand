// Offline shared App proof. Use the signed-in sample server and intercept only this editor's requests.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { buildSyntheticWav } from './voice.mjs'

export async function checkBotDefaults(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['light', 'dark']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            try {
                await checkEditor(await context.newPage(), origin, width)
            } finally {
                await context.close()
            }
        }
    }
}

async function checkEditor(page, origin, width) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    const dialog = page.getByRole('dialog', { name: 'Bot defaults' })
    const control = name => dialog.getByRole('button', { name, exact: true })
    const toggle = name => dialog.getByRole('switch', { name })
    const tap = locator => width === 360 ? locator.tap() : locator.press('Enter')
    const act = name => tap(control(name))
    const alternate = name => width === 360 ? control(name).press('Space') : control(name).tap()
    async function fit(words) {
        await dialog.getByText(words).first().waitFor()
        assert.ok(await dialog.evaluate(node => node.scrollWidth <= window.innerWidth &&
            [...node.querySelectorAll('[role=button], [role=switch], input')].every(item => {
                const box = item.getBoundingClientRect()
                return box.x >= 0 && box.right <= window.innerWidth + 1 && box.height >= 44
            })))
    }
    const id = randomUUID()
    const model = 'sample-model-'.repeat(12)
    const source = { connectionId: id, connectionName: 'Sample speech', model: 'sample-read',
        isServer: false, isPrivateAddress: false }
    const live = { connectionId: id, model: 'sample-live', voice: null }
    const state = {
        defaults: {
            modelConnectionId: null, model: null, voice: null, memoryEnabled: true, memoryChangeable: true,
            sandboxPolicy: 'none', sandboxNetwork: 'off', sandboxDesktop: false, sandboxChangeable: true,
            maxSteps: 10, maxTokens: null, maxDelegations: 0, limitsChangeable: true,
        },
        openNetworkAllowed: false, desktopAllowed: false,
    }
    const change = {
        botId: randomUUID(), botName: 'Sample bot for ' + 'a long review '.repeat(12),
        now: 'Remembers people', after: 'Remembers nothing',
    }
    const extra = { ...change, botId: randomUUID(), botName: 'Sample additional bot' }
    const preview = (setting, version = 1) => ({
        setting, changes: version === 1 ? [change] : [change, extra], fingerprint: setting + version,
    })
    const loading = Promise.withResolvers()
    let role = width === 360 ? 'admin' : 'owner'
    let reads = 0
    const saves = [], applies = [], previews = []
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = role
        await route.fulfill({ json: session })
    })
    await page.route('**/model-connections', route => route.fulfill({ json: [
        { id, name: 'Sample connection', status: 'ready', kind: 'sample', hasKey: false },
    ] }))
    await page.route('**/model-connections/*/models', route => route.fulfill({ json: [
        { model, displayName: 'Sample model', state: 'available', lastSeenAt: '2026-12-19', capabilities: {} },
    ] }))
    await page.route('**/voice/options', route => route.fulfill({ json: {
        listen: { sources: [] }, speak: { sources: [source] }, live: { sources: [] }, limits: {},
    } }))
    await page.route('**/voice/voices?*', route => route.fulfill({ json: [{ id: 'clear', name: 'Sample clear' }] }))
    await page.route('**/voice/speak', route => route.fulfill({
        contentType: 'audio/wav', body: buildSyntheticWav({ durationMs: 5000 }),
    }))
    await page.route('**/bot-defaults**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path.endsWith('/apply/memory')) return reply(preview('memory'))
        if (path.endsWith('/apply/limits')) return reply({ ...preview('limits'), changes: [] })
        if (request.method() === 'GET') {
            if (++reads === 1) {
                await loading.promise
                return reply({ title: 'Sample defaults unavailable. Try again.' }, 503)
            }
            return reply(state)
        }
        const body = request.postDataJSON()
        if (path.endsWith('/preview')) {
            previews.push(body)
            if (body.maxSteps === 7) return reply({ ...preview('lock', 3), changes: [] })
            return reply(preview('lock'))
        }
        if (path.endsWith('/apply')) {
            applies.push(body)
            return applies.length === 1 ? reply(preview('memory', 2), 409) : reply([change, extra])
        }
        saves.push(body)
        if (saves.length === 1) return reply({ title: 'Sample save failed. Review again.' }, 400)
        if (saves.length === 2) return reply(preview('lock', 2), 409)
        state.defaults = body.defaults
        return reply(state)
    })
    async function open() {
        await page.goto(origin)
        await tap(button('Settings'))
        await tap(button('Bot defaults'))
    }
    await open()
    await fit('Loading bot defaults…')
    loading.resolve()
    await fit('Sample defaults unavailable.')
    await act('Try again')
    await fit('Choose when creating a bot')
    await act('Sandbox')
    for (const name of ['Desktop', 'Open internet']) assert.ok(await toggle(name).isDisabled())
    await act('Sandbox policy, Private')
    await fit('This server blocks desktop access.')
    for (const name of ['Desktop', 'Open internet']) assert.ok(await toggle(name).isDisabled())
    await act('Sandbox policy, No sandbox')
    await act('Back')
    await act('Run limits')
    await act('Preview for all bots')
    await fit('No bot settings would change.')
    assert.equal(await control('Confirm and apply').count(), 0)
    await act('Back')
    const steps = dialog.getByLabel('Model calls')
    await steps.fill('0')
    await act('Review changes')
    await fit(/Give the limit on model calls/)
    await steps.fill('12')
    state.defaults.maxSteps = 9
    await act('Review changes')
    await fit('Someone else changed')
    assert.equal(previews.length, 0)
    await act('Back to edits')
    assert.equal(await steps.inputValue(), '12')
    await act('Review changes')
    await act('Discard edits and reload')
    await act('Run limits')
    assert.equal(await steps.inputValue(), '9')
    await steps.fill('8')
    await page.keyboard.press('Escape')
    await page.keyboard.press('Escape')
    await act('Keep editing')
    await act('Model')
    await act('Model connection, Sample connection')
    await act('Saved models, Sample model, ' + model)
    await act('Back')
    await act('Voice')
    await control('Speech model, Use space default').waitFor()
    assert.equal(await control('Play a sample').count(), 0)
    await act('Speech model, Sample speech, sample-read')
    await act('Voice, Sample clear')
    const sample = page.waitForRequest('**/voice/speak')
    await alternate('Play a sample')
    assert.equal((await sample).postDataJSON().voice, 'clear')
    await act('Stop sample')
    await act('Back')
    await act('Memory')
    await tap(toggle('Remember people'))
    await toggle('Allow bots').press('Space')
    assert.equal(await control('Preview for all bots').count(), 0)
    Object.assign(state.defaults, { maxTokens: 500, voice: { speak: null, live }, laterField: 'sample' })
    const expected = {
        ...state.defaults, maxSteps: 8, memoryEnabled: false, memoryChangeable: false,
        modelConnectionId: id, model, voice: { speak: { connectionId: id, model: 'sample-read', voice: 'clear' }, live },
    }
    await act('Review changes')
    await fit('After — Remembers nothing')
    await fit('Your draft — Sample connection')
    assert.deepEqual(previews, [expected])
    assert.equal(saves.length, 0)
    await act('Back')
    await act('Review changes')
    await act('Confirm and save')
    await fit('Sample save failed.')
    assert.equal(await toggle('Remember people').getAttribute('aria-checked'), 'false')
    await act('Review changes')
    await act('Confirm and save')
    await fit('Sample additional bot')
    assert.equal(saves.length, 2)
    await act('Confirm and save')
    await fit('Bot defaults saved.')
    assert.deepEqual(saves, ['lock1', 'lock1', 'lock2'].map(fingerprint => ({ defaults: expected, fingerprint })))
    await alternate('Memory')
    await alternate('Preview for all bots')
    await fit('Now — Remembers people')
    assert.equal(applies.length, 0)
    await alternate('Confirm and apply')
    await fit('Sample additional bot')
    assert.equal(applies.length, 1)
    await alternate('Confirm and apply')
    await fit('Updated 2 bots.')
    assert.deepEqual(applies, ['memory1', 'memory2'].map(fingerprint => ({ setting: 'memory', fingerprint })))
    await alternate('Run limits')
    await steps.fill('7')
    await alternate('Review changes')
    await fit('No bot settings would change.')
    assert.equal(saves.length, 3)
    await alternate('Confirm and save')
    await fit('Bot defaults saved.')
    assert.deepEqual(saves.at(-1), { defaults: { ...expected, maxSteps: 7 }, fingerprint: 'lock3' })
    await act('Close bot defaults')
    await dialog.waitFor({ state: 'hidden' })
    state.openNetworkAllowed = state.desktopAllowed = true
    await tap(button('Bot defaults'))
    await act('Sandbox')
    for (const name of ['Desktop', 'Open internet']) assert.ok(await toggle(name).isDisabled())
    await act('Sandbox policy, Private')
    for (const name of ['Desktop', 'Open internet']) await tap(toggle(name))
    await act('Sandbox policy, No sandbox')
    assert.equal(await control('Review changes').count(), 0)
    await act('Sandbox policy, Private')
    for (const name of ['Desktop', 'Open internet']) assert.equal(await toggle(name).getAttribute('aria-checked'), 'true')
    await act('Back')
    await act('Close bot defaults')
    await act('Discard changes')
    assert.equal(saves.length, 4)
    await dialog.waitFor({ state: 'hidden' })
    role = 'member'
    await open()
    await fit('Only space owners and admins')
    await fit('Handoffs — 0')
    assert.equal(await dialog.getByRole('button').count(), 1)
    await control('Close bot defaults').waitFor()
    assert.equal(await dialog.getByRole('switch').count(), 0)
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(errors, [])
}
