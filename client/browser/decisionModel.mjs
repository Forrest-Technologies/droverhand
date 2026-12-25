// Run with the browser proof's signed-in sample context before it closes.
import { reloadScreen, openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkDecisionModel(context, origin, checkLayouts) {
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', (error) => errors.push(error))
    await page.goto(origin)
    const button = (name) => page.getByRole('button', { name, exact: true })
    const field = (label) => page.getByLabel(label, { exact: true })
    const text = (value) => page.getByText(value, { exact: true })
    const fast = page.getByRole('switch', { name: 'Fast computer use' })
    const key = randomUUID()
    const name = 'sample-model-'.repeat(14)
    const account = {
        kind: 'sample', displayName: 'Sample account', addressRule: 'account', keyRule: 'required',
        keyLabel: 'API token', defaultModel: name, modelChoices: [name, 'sample-other'],
    }
    const endpoint = {
        kind: 'other', displayName: 'Sample server', addressRule: 'address', addressLabel: 'Resource address',
        keyRule: 'optional',
    }
    const state = {
        connection: null, judgedRules: 2, judgedRulesAllowed: true, kinds: [account, endpoint],
        fastComputerUse: false, fastComputerUseAllowed: true,
    }
    const loading = Promise.withResolvers()
    const saving = Promise.withResolvers()
    const oldRead = Promise.withResolvers()
    const readingOldSpace = Promise.withResolvers()
    let switching = false
    let reads = 0
    let tests = 0
    let removals = 0
    let replacements = 0
    await page.route('**/model-connections', (route) => route.fulfill({ json: [] }))
    await page.route('**/decision-model**', async (route) => {
        const request = route.request()
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (request.method() === 'GET') {
            if (switching) {
                if (request.url().includes('/other-space/')) return reply({ ...state, connection: null })
                readingOldSpace.resolve()
                await oldRead.promise
                return reply(state)
            }
            if (++reads === 1) {
                await loading.promise
                return reply({}, 503)
            }
            return reply(state)
        }
        if (request.method() === 'DELETE') {
            removals++
            state.connection = null
            return route.fulfill({ status: 204 })
        }
        if (request.url().endsWith('/test')) {
            if (++tests === 2) return reply({}, 404)
            if (tests === 4) return reply({
                connection: state.connection, succeeded: false, failure: 'retry_later', message: 'Try later.',
            })
            const succeeded = tests > 2
            const message = succeeded ? 'Sample connection passed.' : 'The sample provider could not answer.'
            state.connection.status = succeeded ? 'ready' : 'failed'
            state.connection.lastError = succeeded ? null : message
            return reply({ connection: state.connection, succeeded, failure: succeeded ? null : 'unreachable', message })
        }
        const body = request.postDataJSON()
        if (request.url().endsWith('/fast-computer-use')) {
            state.fastComputerUse = body.enabled
            return reply(body)
        }
        assert.ok(body.apiKey === key)
        if (request.url().endsWith('/key')) {
            assert.deepEqual(Object.keys(body), ['apiKey'])
            if (++replacements === 1) return reply({ title: key }, 400)
            state.connection.status = 'pending'
            return reply(state.connection)
        }
        assert.equal(body.account, 'sample-account')
        assert.equal(body.inputPricePerMillion, 0.15)
        assert.equal(body.model, name)
        await saving.promise
        state.connection = {
            kind: body.kind, displayName: account.displayName, account: body.account, model: body.model,
            inputPricePerMillion: body.inputPricePerMillion, hasKey: true, status: 'pending',
        }
        return reply(state.connection)
    })
    await openMore(page)
    await button('Connections').click()
    await button('Decision model').press('Enter')
    await text('Loading decision model…').waitFor()
    await checkLayouts(page, text('Loading decision model…'))
    loading.resolve()
    await button('Try again').waitFor()
    await checkLayouts(page, page.getByRole('alert').getByText(/./).first())
    await button('Try again').click()
    await button('Connect decision model').waitFor()
    await checkLayouts(page, text('No decision model is connected to this space.'))
    assert.equal(await fast.count(), 0)
    await button('Connect decision model').click()
    await field('API token').fill(key)
    await button('Provider, Sample server').press('Space')
    await field('Resource address').waitFor()
    assert.equal(await field('API key (optional)').inputValue(), '')
    await button('Provider, Sample account').click()
    await field('API token').fill(key)
    await button('Save decision model').click()
    await page.getByRole('alert').getByText(/Enter the account ID/).waitFor()
    assert.equal(await field('API token').inputValue(), '')
    await field('Account ID').fill('sample-account')
    await field('USD per million input tokens').fill('0.15')
    await checkLayouts(page, field('API token'))
    await page.setViewportSize({ width: 360, height: 800 })
    await field('API token').fill(key)
    assert.equal(await field('API token').getAttribute('type'), 'password')
    await field('API token').press('Enter')
    await button('Saving…').waitFor()
    assert.equal(await field('API token').inputValue(), '')
    saving.resolve()
    await button('Test connection').click()
    await text('Test failed').waitFor()
    await checkLayouts(page, text('The sample provider could not answer.'))
    assert.equal(await fast.count(), 0)
    await button('Test connection').press('Enter')
    await page.getByRole('alert').getByText(/Couldn’t run the test/).waitFor()
    await text('Test failed').waitFor()
    await button('Test connection').click()
    await text('Sample connection passed.').waitFor()
    await button('Test connection').press('Space')
    await text('Test unsuccessful. Try later.').waitFor()
    await fast.press('Space')
    await page.getByRole('switch', { checked: true }).waitFor()
    await checkLayouts(page, text('Ready'))
    await button('Change decision model').click()
    assert.equal(await field('USD per million input tokens').inputValue(), '0.15')
    await text('Leave blank to keep the saved key.').waitFor()
    await button('Cancel').press('Enter')
    await button('Replace key').click()
    await field('API token').fill(key)
    await button('Save key').click()
    await page.getByRole('alert').waitFor()
    assert.equal(await field('API token').inputValue(), '')
    assert.ok(!(await page.locator('body').innerText()).includes(key))
    await field('API token').fill(key)
    await button('Save key').press('Enter')
    await text('Awaiting a connection test').waitFor()
    await fast.click()
    await fast.waitFor({ state: 'detached' })
    assert.equal(state.fastComputerUse, false)
    state.kinds = []
    state.judgedRulesAllowed = false
    state.fastComputerUseAllowed = false
    await button('Reload saved connections').click()
    await text('This server no longer offers the saved provider.').waitFor()
    await text('This server does not allow the model to check sentence rules.').waitFor()
    await text('This server does not allow fast computer use.').waitFor()
    for (const title of ['Test connection', 'Replace key', 'Change decision model']) {
        assert.equal(await button(title).count(), 0)
    }
    await button('Remove decision model').press('Enter')
    await page.getByText(/2 enabled rules will lose/).waitFor()
    await button('Cancel').click()
    assert.equal(removals, 0)
    await button('Remove decision model').click()
    await button('Confirm removal').press('Space')
    await text('No decision model is connected to this space.').waitFor()
    assert.equal(removals, 1)
    assert.equal(await button('Connect decision model').count(), 0)
    assert.ok(!(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).includes(key))
    state.kinds = [account]
    state.connection = { kind: account.kind, displayName: account.displayName, model: name, status: 'ready', hasKey: true }
    state.fastComputerUseAllowed = true
    await page.route('**/api/session', async (route) => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = 'member'
        session.spaces.push({ ...session.spaces[0], id: 'other-space', name: 'Other sample space', slug: 'other' })
        await route.fulfill({ json: session })
    })
    await reloadScreen(page, origin, '/connections/decision-model')
    await openMore(page, true)
    await button('Connections').press('Enter')
    await button('Decision model').click()
    await text('Ready').waitFor()
    assert.equal(await fast.count(), 0)
    for (const title of ['Test connection', 'Replace key', 'Change decision model', 'Remove decision model']) {
        assert.equal(await button(title).count(), 0)
    }
    // The other sections stay in reach, in the same menu as everywhere else in Connections.
    const sections = ['Models', 'Tools', 'Decision model', 'Git', 'Phone', 'Extensions']
    for (const width of [360, 1280]) {
        await page.setViewportSize({ width, height: 800 })
        for (const section of sections) assert.ok(await button(section).isVisible(), `${section} at ${width}`)
        assert.equal(await button('All connections').count(), 0)
        // SectionPane measures the space left by the rail after the window changes.
        // The old buttons stay mounted and visible throughout this layout pass.
        await page.waitForFunction(({ button, status, wide }) => {
            const menu = button.getBoundingClientRect()
            const content = status.getBoundingClientRect()
            return wide ? menu.right <= content.left : menu.bottom <= content.top
        }, { button: await button('Decision model').elementHandle(), status: await text('Ready').elementHandle(),
            wide: width === 1280 }, { timeout: 5000 })
        // The sidebar can update a frame after the section pane. Wait for its
        // other desktop-only destination before counting Skills.
        await button('Knowledge').waitFor({ state: width === 1280 ? 'visible' : 'detached' })
        assert.equal(await button('Skills').count(), width === 1280 ? 1 : 0)
        const menu = await button('Decision model').boundingBox()
        const content = await text('Ready').boundingBox()
        assert.ok(width === 1280 ? menu.x + menu.width <= content.x : menu.y + menu.height <= content.y)
    }
    await button('Models').press('Enter')
    await text('Ready').waitFor({ state: 'detached' })
    switching = true
    await button('Decision model').click()
    await text('Loading decision model…').waitFor()
    await page.route('**/spaces/other-space/**', (route) => {
        if (route.request().url().endsWith('/decision-model')) return route.fallback()
        return route.fulfill({ json: [] })
    })
    await readingOldSpace.promise
    await button('Settings').click()
    await button('Other sample space').press('Enter')
    await text('No bots in this space.').waitFor()
    await openMore(page)
    await button('Connections').click()
    await button('Decision model').click()
    await text('No decision model is connected to this space.').waitFor()
    const oldResponse = page.waitForResponse((response) => response.url().endsWith('/decision-model'))
    oldRead.resolve()
    await (await oldResponse).finished()
    await text('No decision model is connected to this space.').waitFor()
    assert.equal(await text(name).count(), 0)
    assert.deepEqual(errors, [])
    await page.close()
}
