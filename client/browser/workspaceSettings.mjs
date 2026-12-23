// Signed-in loopback samples. No provider calls or shared browser storage.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import day from '../assets/daybreak.json' with { type: 'json' }

export async function checkWorkspaceSettings(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['light', 'dark']) {
            const context = await browser.newContext({ storageState, colorScheme, viewport: { width, height: 800 } })
            try {
                await check(await context.newPage(), origin, width, colorScheme)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, origin, width, colorScheme) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    // Keyboard presses need the same readiness check as pointer clicks during a space change.
    const enabled = name => button(name).and(page.locator(':not([aria-disabled="true"])'))
    const act = name => width === 360 ? button(name).click() : enabled(name).press('Enter')
    const alternate = name => width === 360 ? enabled(name).press('Space') : button(name).click()
    const text = name => page.getByText(name, { exact: true })
    async function fit(words) {
        await text(words).first().waitFor()
        assert.ok(await page.evaluate(() => {
            const root = document.querySelector('[role=dialog]') ?? document.body
            return root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button],input')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })
        }), 'Settings controls must fit at ' + width + ' for ' + words)
    }

    const other = randomUUID()
    let role = width === 360 ? 'admin' : 'owner'
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = role
        session.spaces.push({ id: other, role: 'member', kind: 'team', name: 'Sample second space', slug: 'second' })
        await route.fulfill({ json: session })
    })
    await page.route('**/spaces/' + other + '/**', route => route.fulfill({ json: [] }))
    const theme = structuredClone(day)
    theme.id = 'sample-midnight'
    theme.name = 'Sample midnight'
    theme.intent = 'High contrast text with blue accents.'
    theme.light.color.text = '#000000'
    theme.dark.color.text = '#ffffff'
    const source = 'Sample extension ' + 'with a long name '.repeat(4).trim()
    const record = { id: theme.id, name: theme.name, source, file: JSON.stringify(theme) }
    const bad = { ...record, id: 'sample-invalid', name: 'Sample invalid', file: '{}' }
    let themes = [bad, record]
    let failThemes = true
    let accountWrites = 0
    await page.route('**/api/account/appearance', route => {
        if (route.request().method() === 'GET') {
            // An older client may have put an extension id in the account preference.
            return route.fulfill({ json: { themeId: theme.id, mode: 'system', accent: 'theme', liveness: 'trail' } })
        }
        const sent = route.request().postDataJSON()
        assert.equal(sent.themeId, day.id)
        assert.equal(sent.liveness, 'trail')
        accountWrites++
        return route.fulfill({ status: 204 })
    })
    await page.route('**/spaces/*/themes', route => {
        if (failThemes) return route.fulfill({ status: 503, json: {} })
        return route.fulfill({ json: themes })
    })
    const open = async () => {
        await page.goto(origin)
        await act('Settings')
    }
    await open()
    await fit('Couldn’t load extension themes. You can still use a built-in theme.')
    failThemes = false
    await alternate('Try again')
    const ink = () => text('Appearance').evaluate(node => getComputedStyle(node).color)
    const builtin = await ink()
    const selected = colorScheme === 'light' ? 'rgb(0, 0, 0)' : 'rgb(255, 255, 255)'
    const option = theme.name + ', ' + source
    await act('Choose theme')
    await fit(theme.name)
    await fit(theme.intent)
    assert.equal(await ink(), builtin)
    assert.equal(await text(bad.name).count(), 0)
    await alternate(option)
    await fit('Save on this device')
    assert.equal(await ink(), selected)
    await act('Discard')
    await button('Discard').waitFor({ state: 'hidden' })
    assert.ok(await button('Choose theme').evaluate(node => node === document.activeElement))
    assert.equal(await ink(), builtin)
    await alternate('Choose theme')
    await act(option)
    await alternate('Save on this device')
    await fit('Saved on this device')
    await open()
    await fit('Saved on this device')
    assert.equal(await ink(), selected)
    await act('Sample second space')
    await act('Settings')
    await act('Choose theme')
    await fit(theme.name)
    await fit('Daybreak')
    assert.equal(await ink(), builtin)
    await act('Sample space 1844')
    await act('Settings')
    await fit('Saved on this device')
    themes = []
    await act('Choose theme')
    await fit('No extension themes available.')
    await fit('This theme isn’t available here. You’re seeing Daybreak.')
    assert.equal(await ink(), builtin)
    assert.equal(accountWrites, 0)
    await alternate('Hide themes')
    await act('Use account theme')
    await button('Use account theme').waitFor({ state: 'hidden' })
    assert.equal(accountWrites, 0)
    await alternate('Black')
    await act('Save for account')
    await button('Discard').waitFor({ state: 'hidden' })
    assert.equal(accountWrites, 1)
    await act('System')
    await alternate('Save for account')
    await button('Discard').waitFor({ state: 'hidden' })
    assert.equal(accountWrites, 2)

    const loading = Promise.withResolvers()
    const refreshing = Promise.withResolvers()
    let healthReads = 0
    let policyReads = 0
    await page.route('**/api/status', route => {
        policyReads++
        if (policyReads === 2) return route.fulfill({ status: 503, json: {} })
        const rule = { rule: 'AllowToolConnections', setting: 'true', isEnforced: true, enforcedBy: 'Sample gate' }
        return route.fulfill({ json: { preset: 'self_hosted', rules: [rule, {
            ...rule, rule: 'SampleLongRule'.repeat(8), setting: 'false', isEnforced: false,
        }] } })
    })
    await page.route('**/spaces/*/status', async route => {
        if (++healthReads === 3) await refreshing.promise
        await loading.promise
        if (healthReads === 1) return route.fulfill({ status: 503, json: {} })
        if (healthReads === 2) return route.fulfill({ json: { serverRowsShown: false, rows: [] } })
        return route.fulfill({ json: { serverRowsShown: true, rows: [
            { area: 'server', name: 'Sample database', state: 'ok', checkedAt: null, summary: 'Ready.' },
            { area: 'space', name: 'Sample connection '.repeat(6).trim(), state: 'problem',
                checkedAt: '2026-12-20T16:00:00Z', summary: 'Check the saved key.' },
        ] } })
    })
    await act('Status')
    await fit('Loading health checks…')
    await fit('AllowToolConnections')
    loading.resolve()
    await fit('Server status is temporarily unavailable.')
    await alternate('Try again')
    await fit('No checks reported.')
    await fit('Server policy hides server health checks in this space.')
    await act('Refresh status')
    await fit('Refreshing saved checks…')
    await fit('Server policy hides server health checks in this space.')
    assert.ok(await button('Refresh status').isDisabled())
    refreshing.resolve()
    await fit('Sample database')
    await fit('Problem')
    await fit('Check the saved key.')
    await fit('Server status is temporarily unavailable.')
    await alternate('Try again')
    await fit('AllowToolConnections')
    assert.equal(healthReads, 3)
    await page.getByLabel('Filter policy rules').fill('missing')
    await fit('No matching rules. Try a different search.')
    await alternate('Close status')

    const connection = { id: randomUUID(), kind: 'openai_compatible', name: 'Sample connection', status: 'ready', hasKey: true }
    const first = { connectionId: connection.id, model: 'sample-first' }
    const second = { connectionId: connection.id, model: 'sample-second' }
    const models = [{ ...first, name: 'Sample first' }, { ...second, name: 'Sample second' },
        { ...second, model: 'sample-long', name: 'Sample long name '.repeat(8).trim() }]
    let fallbacks = [first]
    const writes = []
    let missing = true
    await page.route('**/model-connections', route => route.fulfill({ json: [connection] }))
    await page.route('**/spaces/*/models', route => {
        if (missing) return route.fulfill({ status: 503, json: {} })
        return route.fulfill({ json: { models, unavailable: [] } })
    })
    await page.route('**/model-fallbacks', route => {
        if (route.request().method() === 'PUT') {
            writes.push(route.request().postDataJSON())
            if (writes.length === 1) return route.fulfill({ status: 503, json: {} })
            fallbacks = writes.at(-1).fallbacks
        }
        return route.fulfill({ json: { fallbacks } })
    })
    await act('Fallback models')
    await fit('Couldn’t load available models.')
    missing = false
    await alternate('Retry unavailable models')
    await fit('1. Sample first')
    await act('Add fallback')
    await fit(models[2].name)
    await alternate('Add a fallback, Sample second, Sample connection — sample-second')
    const move = 'Move up Sample second, Sample connection, fallback 2'
    const grip = index => page.getByTestId('drag-fallback-' + index)
    await grip(1).scrollIntoViewIfNeeded()
    const firstBox = await grip(0).boundingBox()
    const lastBox = await grip(1).boundingBox()
    await page.mouse.move(lastBox.x + 12, lastBox.y + 12)
    await page.mouse.down()
    await page.mouse.move(firstBox.x + 12, firstBox.y + 12, { steps: 6 })
    await page.keyboard.press('Escape')
    await page.mouse.up()
    await fit('1. Sample first')
    await grip(1).dragTo(grip(0))
    await fit('1. Sample second')
    await grip(0).dragTo(grip(1))
    await fit('1. Sample first')
    assert.equal(writes.length, 0)
    await act(move)
    await fit('1. Sample second')
    await button('Move down Sample second, Sample connection, fallback 1').and(page.locator(':focus')).waitFor()
    await act('Close fallback models')
    await alternate('Keep editing')
    await act('Save order')
    await fit('Couldn’t confirm the save. Your draft is here. Try saving again or reload the saved order.')
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.startsWith('Couldn’t confirm the save'))
    await alternate('Save order')
    await fit('Fallback order saved.')
    assert.deepEqual(writes, [{ fallbacks: [second, first] }, { fallbacks: [second, first] }])
    await act('Remove Sample first, Sample connection, fallback 2')
    fallbacks = []
    await alternate('Save order')
    await fit('Someone changed the space list. Reload the saved order before editing again.')
    assert.equal(writes.length, 2)
    await act('Reload saved order')
    await alternate('Discard draft')
    await fit('No fallback models. Bots using this list have only their primary model.')
    await alternate('Close fallback models')

    fallbacks = [second]
    role = 'member'
    await open()
    await alternate('Status')
    await fit('Only space owners and admins can see health checks.')
    await fit('AllowToolConnections')
    assert.equal(healthReads, 3)
    assert.equal(policyReads, 4)
    await act('Close status')
    await alternate('Fallback models')
    await fit('Owners and admins change the space fallback list. You can read it.')
    await fit('1. Sample second')
    assert.equal(await button('Remove Sample second, Sample connection, fallback 1').count(), 0)
    assert.equal(await button('Add fallback').count(), 0)
    assert.equal(await button('Save order').count(), 0)
    assert.deepEqual(errors, [])
}
