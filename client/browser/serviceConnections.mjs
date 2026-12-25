// Run with the signed-in sample context, before sign-out.
import { reloadScreen, openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkServiceConnections(context, origin, checkLayouts) {
    const page = await context.newPage()
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    const text = value => page.getByText(value, { exact: true })
    const field = name => page.getByLabel(name, { exact: true })
    const back = () => button('Back to connections').click()
    const check = async value => {
        await text(value).waitFor()
        await checkLayouts(page, text(value))
        await page.setViewportSize({ width: 360, height: 800 })
    }
    const secret = randomUUID()
    const masked = async label => {
        assert.equal(await field(label).getAttribute('type'), 'password')
        await field(label).fill(secret)
    }
    const assertPrivate = async () => {
        assert.ok(!(await page.locator('body').innerText()).includes(secret))
        assert.ok(!(await page.evaluate(() => JSON.stringify([sessionStorage, localStorage]))).includes(secret))
    }
    page.on('console', message => { if (message.text().includes(secret)) errors.push('Secret in console') })
    page.on('request', request => {
        if (!request.url().startsWith(origin + '/') || request.url().includes(secret)) errors.push('Unexpected URL')
    })
    await page.route('**/model-connections', route => route.fulfill({ json: [] }))
    await page.goto(origin)
    await openMore(page, true)
    await button('Connections').press('Enter')
    await button('Connect a model').waitFor()
    const bot = { id: randomUUID(), name: 'Sample builder', handle: 'builder', status: 'ready', model: 'sample' }
    await page.route('**/spaces/*/bots', route => route.fulfill({ json: [bot] }))
    const host = { kind: 'sample', displayName: 'Sample host', gitHost: 'git.example.test',
        setupProblem: null, installAddress: null, acceptsPersonalAccess: true }
    const account = { id: randomUUID(), login: 'sample', host: host.kind, hostName: host.displayName, kind: 'user',
        connectedAt: new Date().toISOString(), connectedBy: 'Sample owner', bots: [], label: null,
        isPersonal: false, usesPersonalAccess: false }
    const attemptId = randomUUID()
    const userCode = randomUUID().slice(0, 8)
    const found = [{ id: 'sample', login: 'sample', kind: 'user', connected: false }]
    const loading = Promise.withResolvers()
    let first = true
    let accounts = []
    let grants = 0
    let signIns = 0
    let tokens = 0
    await page.route('**/spaces/*/git**', async route => {
        const req = route.request()
        const path = new URL(req.url()).pathname.split('/git')[1]
        const reply = json => route.fulfill({ json })
        if (!path && first) {
            first = false
            await loading.promise
            return route.fulfill({ status: 503, json: {} })
        }
        if (!path) return reply({ accounts, hosts: [host], personalAccessIsPrivate: true })
        if (path === '/sign-in') return reply({ attemptId, verificationAddress: 'https://git.example.test/login',
            expiresAt: new Date(Date.now() + 60000).toISOString(), intervalSeconds: 1, userCode })
        if (path === '/sign-in/' + attemptId) {
            signIns++
            return reply({ state: 'done', accounts: found, problem: null })
        }
        if (path === '/token') {
            assert.ok(req.postDataJSON().token === secret)
            if (++tokens === 1) return route.fulfill({ status: 400, json: { title: secret } })
            return reply({ attemptId, accounts: found })
        }
        if (path === '/accounts') {
            assert.deepEqual(req.postDataJSON(), { attemptId, accountId: 'sample', label: null })
            accounts = [{ ...account, isPersonal: !!tokens, usesPersonalAccess: !!tokens }]
            return reply(accounts[0])
        }
        if (path.endsWith('/repositories')) return reply([{ name: 'sample-repo', isPrivate: true }])
        if (path.endsWith('/access')) {
            const { bots } = req.postDataJSON()
            assert.deepEqual(bots, [{ botId: bot.id, access: 'read', repositories: ['sample-repo'] }])
            grants++
            accounts[0].bots = [{ ...bots[0], botName: bot.name }]
            return reply(accounts[0])
        }
        assert.equal(req.method(), 'DELETE')
        accounts = []
        return route.fulfill({ status: 204 })
    })
    await button('Git').click()
    await check('Loading Git accounts…')
    loading.resolve()
    await button('Try again').waitFor()
    await checkLayouts(page, page.getByRole('alert').getByText(/./).first())
    await button('Try again').press('Enter')
    await check('Connect an account, then choose which bots can use its repositories.')
    await button('Connect Sample host').click()
    await button('Start sign-in').press('Enter')
    await text(userCode).waitFor()
    await back()
    await button('Connect Sample host').click()
    await button('Start sign-in').click()
    await button('Connect sample').press('Enter')
    assert.equal(signIns, 1)
    await button('Edit bot access').click()
    await button('Bot, Sample builder, builder').press('Enter')
    await button('Permissions, Read only').click()
    assert.ok(await button('Review access').isDisabled())
    await button('Repositories, sample-repo, Private').press('Enter')
    await check('Repository access')
    await button('Review access').click()
    assert.equal(grants, 0)
    await button('Save access').press('Enter')
    await button('Edit bot access').waitFor()
    assert.equal(grants, 1)
    await button('Disconnect account').click()
    await button('Cancel').press('Enter')
    assert.equal(accounts.length, 1)
    await button('Disconnect account').press('Enter')
    await button('Confirm removal').click()
    await button('Connect Sample host').press('Enter')
    await button('Use a token').click()
    await check('This token works only in your runs. Space admins can see the account and label.')
    await masked('Personal access token')
    await button('Check token').press('Enter')
    await page.getByRole('alert').waitFor()
    assert.equal(await field('Personal access token').inputValue(), '')
    await assertPrivate()
    await masked('Personal access token')
    await button('Check token').click()
    await button('Connect sample').click()
    await button('Check token repositories').press('Enter')
    await text('sample-repo').waitFor()
    await button('Edit bot access').click()
    await button('Bot, Sample builder, builder').click()
    await button('Permissions, Full token access').waitFor()
    assert.equal(await button('Permissions, Read only').count(), 0)
    await back()
    await back()

    const provider = { kind: 'sample', displayName: 'Sample phone', keyHint: 'Use a provider key.',
        capabilities: ['calls'], tools: ['phone.call'] }
    const phone = { kind: provider.kind, displayName: provider.displayName, status: 'pending', hasKey: true,
        capabilities: provider.capabilities, tools: [], testedAt: null, lastError: null }
    let connections = []
    let keys = 0
    let rejectKey = true
    let allowed = true
    await page.route('**/phone-connections**', route => {
        const req = route.request()
        const reply = json => route.fulfill({ json })
        if (req.method() === 'GET') return reply({ kinds: [provider], connections, phoneCallsAllowed: allowed })
        if (req.method() === 'DELETE') {
            connections = []
            return route.fulfill({ status: 204 })
        }
        if (req.url().endsWith('/test')) {
            connections = [{ ...phone, status: 'ready', tools: provider.tools }]
            return reply({ connection: connections[0], succeeded: true, message: 'Sample passed.', failure: null })
        }
        assert.ok(req.postDataJSON().apiKey === secret)
        if (rejectKey) {
            rejectKey = false
            return route.fulfill({ status: 400, json: { title: secret } })
        }
        if (keys++) assert.ok(req.url().endsWith('/key'))
        connections = [phone]
        return reply(phone)
    })
    const source = { connectionId: randomUUID(), model: 'sample-live', connectionName: 'Sample speech',
        isServer: false, isPrivateAddress: false }
    const slot = { sources: [] }
    const cellular = { sources: [source] }
    let saves = 0
    const options = { cellular, listen: slot, speak: slot, live: slot, limits: {} }
    await page.route('**/voice/options', route => route.fulfill({ json: options }))
    await page.route('**/voice/voices?**', route => route.fulfill({ json: [{ id: 'sample', name: 'Sample voice' }] }))
    await page.route('**/voice/cellular', route => {
        const { choice } = route.request().postDataJSON()
        if (++saves === 1) {
            assert.deepEqual(choice, { connectionId: source.connectionId, model: source.model, voice: 'sample' })
            cellular.selected = { ...source, automatic: false, voice: choice.voice }
        } else {
            assert.equal(choice, null)
            delete cellular.selected
        }
        return route.fulfill({ json: options })
    })
    await button('Phone').press('Enter')
    await check('No phone provider connected.')
    await button('Connect Sample phone').click()
    await masked('Phone provider key')
    await button('Connect provider').press('Enter')
    await page.getByRole('alert').waitFor()
    assert.equal(await field('Phone provider key').inputValue(), '')
    await assertPrivate()
    await masked('Phone provider key')
    await button('Connect provider').click()
    await check('Needs testing')
    await button('Test provider').click()
    await text('phone.call').waitFor()
    await button('Replace key').press('Enter')
    await masked('Phone provider key')
    await button('Save replacement key').click()
    await text('Needs testing').waitFor()
    assert.equal(keys, 2)
    await button('Disconnect provider').click()
    await button('Confirm removal').press('Enter')
    await button('Change cellular voice').press('Enter')
    await button('Speech model, Sample speech, sample-live').click()
    await button('Voice, Sample voice').press('Enter')
    await check('Speech model')
    await button('Save cellular voice').click()
    await text('Cellular voice saved.').waitFor()
    await text('sample-live').waitFor()
    await button('Change cellular voice').click()
    await button('Speech model, Automatic').press('Enter')
    await button('Save cellular voice').press('Enter')
    await button('Change cellular voice').waitFor()
    await text('Automatic').waitFor()
    assert.equal(saves, 2)
    allowed = false
    await button('Reload saved connections').press('Enter')
    await text('Phone calls are turned off on this server.').waitFor()
    assert.equal(await button('Change cellular voice').count(), 0)
    await assertPrivate()

    const setting = { key: 'token', type: 'secret', label: 'Sample access key' }
    const recipe = { kind: 'mcp_connection', name: 'Sample desk', url: 'http://sample.local/mcp',
        auth: 'header', headerName: 'Authorization', headerTemplate: 'Bearer {token}',
        suggestedTools: [{ name: 'lookup', why: 'Find a sample ticket.' }] }
    const pkg = { version: 2, id: 'sample.desk', name: 'Sample desk extension',
        description: 'Sample description '.repeat(12).trim(), contents: [recipe], settings: [setting] }
    const raw = JSON.stringify(pkg)
    const connection = { name: recipe.name, url: recipe.url, host: 'sample.local', auth: 'header',
        headerName: recipe.headerName, isLocal: true, available: true, asksForHeader: false, dependsOnSettings: false }
    const parts = { settings: [setting], themes: [], rules: [] }
    const details = { packageId: pkg.id, name: pkg.name, description: pkg.description, parts }
    const entry = { ...details, id: randomUUID(), installedAt: new Date().toISOString(), filledSettings: {},
        connection: { ...connection, connectionId: null, status: null, tools: [] } }
    let installed = []
    let imports = 0
    let connects = 0
    await page.route('**/extensions**', route => {
        const req = route.request()
        const reply = json => route.fulfill({ json })
        if (req.method() === 'GET') return reply(installed)
        if (req.method() === 'DELETE') {
            installed = []
            return route.fulfill({ status: 204 })
        }
        if (req.url().endsWith('/connection')) {
            const body = req.postDataJSON()
            assert.ok(body.settings.token === secret && body.acceptLocalAddress === true)
            if (++connects === 1) return route.fulfill({ status: 400, json: { title: secret } })
            entry.connection.connectionId = randomUUID()
            entry.connection.status = 'ready'
            return reply(entry)
        }
        assert.deepEqual(req.postDataJSON(), { package: raw })
        if (req.url().endsWith('/preview')) return reply({ ...details, alreadyInstalled: false,
            connection: { ...connection, suggestedTools: recipe.suggestedTools } })
        imports++
        installed = [entry]
        return reply(entry)
    })
    await button('Extensions').click()
    await check('Preview a file to see the tools, themes, rules and skills it offers.')
    await button('Add extension').press('Enter')
    await field('Extension JSON').fill(raw)
    await button('Preview extension').press('Enter')
    await check('Find a sample ticket.')
    assert.equal(await page.getByRole('link').count(), 0)
    await back()
    assert.equal(imports, 0)
    await button('Add extension').click()
    const picker = page.waitForEvent('filechooser')
    await button('Choose extension file').click()
    await (await picker).setFiles({ name: 'sample.json', mimeType: 'application/json', buffer: Buffer.from(raw) })
    await text('sample.json').waitFor()
    await button('Confirm import').press('Enter')
    await button('Set up tool server').click()
    assert.equal(imports, 1)
    assert.equal(connects, 0)
    const consent = page.getByRole('switch', { name: 'Allow a local or insecure address' })
    await check('Allow a local or insecure address')
    await masked(setting.label)
    assert.ok(await button('Connect tool server').isDisabled())
    await consent.press('Space')
    await button('Connect tool server').click()
    await page.getByRole('alert').waitFor()
    assert.equal(await field(setting.label).inputValue(), '')
    assert.equal(await consent.getAttribute('aria-checked'), 'false')
    await assertPrivate()
    await masked(setting.label)
    await consent.click()
    await button('Connect tool server').press('Enter')
    await text('Connected').waitFor()
    await button('Remove extension').click()
    await button('Cancel').press('Enter')
    assert.equal(installed.length, 1)
    await button('Remove extension').press('Enter')
    await button('Confirm removal').click()
    await button('Add extension').waitFor()
    assert.equal(installed.length, 0)
    await button('Models').press('Enter')
    await button('Connect a model').waitFor()

    await page.route('**/api/session', async route => {
        const response = await route.fetch()
        const session = await response.json()
        session.spaces[0].role = 'member'
        await route.fulfill({ response, json: session })
    })
    allowed = true
    installed = [entry]
    await reloadScreen(page, origin, '/connections')
    await openMore(page)
    await button('Connections').click()
    await button('Extensions').press('Enter')
    await button(pkg.name).click()
    await text('Connected').waitFor()
    assert.equal(await button('Remove extension').count(), 0)
    await back()
    await button(pkg.name).waitFor()
    assert.equal(await button('Add extension').count(), 0)
    await page.route('**/spaces/*/bots/*/git', route => route.fulfill({
        json: [{ host: host.kind, hostName: host.displayName, login: 'sample', access: 'read', repositories: ['sample-repo'] }],
    }))
    await button('Git').press('Enter')
    await button('Bot, Sample builder, builder').click()
    await text('sample-repo').waitFor()
    assert.equal(await button('Connect Sample host').count(), 0)
    assert.equal(await button('Edit bot access').count(), 0)
    await button('Phone').click()
    await text('Ask an owner or admin to change phone settings.').waitFor()
    assert.equal(await button('Connect Sample phone').count(), 0)
    assert.equal(await button('Change cellular voice').count(), 0)
    await assertPrivate()
    assert.deepEqual(errors, [])
    await page.close()
}
