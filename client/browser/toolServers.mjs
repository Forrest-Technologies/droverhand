// Offline v1 fixtures exercise the shared editor in the browser proof's signed-in context.
import { openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkToolServers(context, origin, checkLayouts) {
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', (error) => errors.push(error))
    const button = (name) => page.getByRole('button', { name, exact: true })
    const field = (name) => page.getByLabel(name, { exact: true })
    const text = (value) => page.getByText(value, { exact: true })
    const id = randomUUID()
    const key = randomUUID()
    const name = 'Sample notes ' + 'connection'.repeat(16)
    const url = 'https://tools.example.test/' + 'sample/'.repeat(18)
    const sample = {
        id, name, url, authKind: 'header', trust: 'untrusted', protocolMode: 'automatic', status: 'failed',
    }
    const first = {
        id: randomUUID(), connectionId: id, name: 'sample.search', title: 'Sample search',
        description: 'Sample description', sensitivity: 'read', state: 'available', needsReview: true,
        inputSchema: '{}', definitionHash: 'sample-v2',
        reviewed: { description: 'Previous sample description', inputSchema: '{}' },
    }
    const second = { ...first, id: randomUUID(), name: 'sample.copy', title: 'Sample copy', needsReview: false }
    let server
    let tools = []
    let member = false
    let removals = 0
    let replacements = 0
    let reviews = 0
    let batches = 0
    let signIns = 0
    let reads = 0
    const refreshing = Promise.withResolvers()
    let refreshes = 0
    const loading = Promise.withResolvers()
    await page.route('**/model-connections', (route) => route.fulfill({ json: [] }))
    await page.route('**/api/session', async (route) => {
        const response = await route.fetch()
        const json = await response.json()
        if (member) json.spaces[0].role = 'member'
        return route.fulfill({ json })
    })
    await page.route('**/tool-connections**', async (route) => {
        const req = route.request()
        const path = new URL(req.url()).pathname.split('/tool-connections')[1]
        const method = req.method()
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (method === 'GET' && !path) {
            if (++reads === 1) {
                await loading.promise
                return reply({ title: key }, 503)
            }
            return reply(server ? [server] : [])
        }
        if (method === 'GET' && path === '/' + id + '/tools') return reply(tools)
        if (method === 'POST' && !path) {
            if (req.postDataJSON().authKind === 'oauth') {
                assert.deepEqual(req.postDataJSON(), { name, url, authKind: 'oauth', trust: 'untrusted',
                    protocolMode: 'automatic', signInScope: 'space' })
                server = { ...sample, authKind: 'oauth', signIn: 'needs_sign_in', signInScope: 'space', status: 'pending' }
                return reply({ connection: server, tools, problem: 'Sign in first.' }, 201)
            }
            assert.deepEqual(req.postDataJSON(), { name, url, authKind: 'header', trust: 'untrusted',
                protocolMode: 'automatic', headerName: 'Authorization', headerValue: key })
            server = { ...sample }
            return reply({ connection: server, tools, problem: key }, 201)
        }
        if (method === 'POST' && path.endsWith('/refresh')) {
            refreshes++
            if (refreshes === 3) await refreshing.promise
            server.status = 'ready'
            server.lastListedAt = new Date().toISOString()
            if (refreshes > 1) tools = [first, second]
            return reply({ connection: server, tools, problem: null })
        }
        if (method === 'POST' && path === '/' + id + '/tools/review') {
            assert.deepEqual(req.postDataJSON(), {
                tools: tools.map(({ id, definitionHash }) => ({ toolId: id, definitionHash })),
            })
            if (++batches === 1) {
                tools[1].definitionHash = 'sample-newer'
                return reply({ title: key }, 409)
            }
            tools = tools.map(tool => ({ ...tool, needsReview: false, reviewed: null }))
            return route.fulfill({ status: 204 })
        }
        if (method === 'POST' && path.endsWith('/review')) {
            assert.equal(req.postDataJSON().definitionHash, first.definitionHash)
            if (++reviews === 1) {
                first.definitionHash = 'sample-v3'
                return reply({ title: key }, 409)
            }
            first.needsReview = false
            return reply(first)
        }
        if (method === 'PUT' && path.endsWith('/header')) {
            assert.deepEqual(req.postDataJSON(), { headerName: 'X-Sample', headerValue: key })
            if (++replacements === 1) return reply({ title: key }, 400)
            return reply(server)
        }
        if (method === 'PUT') {
            assert.deepEqual(req.postDataJSON(), { protocolMode: 'session_only', trust: 'trusted' })
            Object.assign(server, req.postDataJSON())
            return reply(server)
        }
        if (path.endsWith('/sign-in')) {
            if (method === 'DELETE') {
                server.signIn = 'needs_sign_in'
                return route.fulfill({ status: 204 })
            }
            assert.deepEqual(req.postDataJSON(), { returnTo: '/' })
            if (++signIns === 1) return reply({ step: 'failed', problem: key })
            return reply({ step: 'redirect', authorizationUrl: 'https://signin.example.test/authorize' })
        }
        if (method === 'DELETE') {
            server = undefined
            tools = []
            removals++
            return route.fulfill({ status: 204 })
        }
        throw new Error('Unexpected tool request')
    })
    async function open() {
        await page.goto(origin)
        await openMore(page)
        await button('Connections').click()
        await button('Tools').press('Enter')
    }
    await open()
    await checkLayouts(page, text('Loading tool connections…'))
    loading.resolve()
    await button('Try again').waitFor()
    await checkLayouts(page, page.getByRole('alert').getByText(/./).first())
    await button('Try again').press('Space')
    await checkLayouts(page, text('No tool servers connected'))
    await page.setViewportSize({ width: 360, height: 800 })
    await button('Add tool server').click()
    await field('Connection name').fill(name)
    await field('MCP server address').fill(url + '?key=sample')
    await button('Sign in').press('Enter')
    const registered = page.getByRole('switch', { name: 'Use a registered client' })
    await registered.press('Space')
    await field('Client secret (optional)').fill(key)
    await button('Header').click()
    await button('Sign in').click()
    assert.equal(await field('Client secret (optional)').inputValue(), '')
    await checkLayouts(page, field('Issuer address'))
    await button('Header').click()
    await field('Header name').fill('Authorization')
    await field('Header value').fill(key)
    await checkLayouts(page, field('Header value'))
    await button('Save and discover tools').press('Enter')
    await page.getByRole('alert').waitFor()
    assert.equal(await field('Header value').inputValue(), '')
    await field('MCP server address').fill(url)
    await field('Header value').fill(key)
    await field('Header value').press('Enter')
    await checkLayouts(page, text('Discovery failed'))
    assert.ok(!(await page.locator('body').innerText()).includes(key))
    await button('Replace header').click()
    assert.equal(await field('Header name').inputValue(), '')
    assert.equal(await field('Header value').getAttribute('type'), 'password')
    await field('Header name').fill('X-Sample')
    await field('Header value').fill(key)
    await button('Replace header').click()
    await page.getByRole('alert').waitFor()
    assert.ok(!(await page.locator('body').innerText()).includes(key))
    assert.equal(await field('Header value').inputValue(), '')
    await field('Header value').fill(key)
    await button('Replace header').press('Enter')
    await button('Edit connection').click()
    await button('Protocol, Session only').press('Space')
    await page.getByRole('switch', { name: 'Trust read-only hints' }).click()
    await button('Save changes').click()
    await text('Session only protocol, trusted').waitFor()
    await button('Discover tools').press('Space')
    await text('The server returned no tools. Check which tools this account can access.').waitFor()
    await button('Refresh tools').click()
    await checkLayouts(page, text('Needs review'))
    await field('Search tools').fill('unknown')
    await button('No matches. Clear search').press('Enter')
    await field('Search tools').fill('search')
    await button('Refresh tools').click()
    await text('Discovering tools…').waitFor()
    assert.equal(await button('Sample search').isEnabled(), false)
    assert.equal(await field('Search tools').inputValue(), 'search')
    refreshing.resolve()
    await text('Tools updated.').waitFor()
    assert.equal(await field('Search tools').inputValue(), 'search')
    const access = { ...second, toolId: second.id, source: 'connection', connectionName: name,
        grant: 'off', ceiling: 'allow', ceilingBotName: null, alwaysAsks: false, reviewed: null, setup: null }
    let saves = 0
    const botId = randomUUID()
    await page.route('**/bots', route => route.fulfill({ json: [
        { id: botId, name: 'Sample bot 1844', handle: 'sample', status: 'ready', model: 'sample' },
    ] }))
    await page.route('**/bots/' + botId + '/tools**', route => {
        if (route.request().method() === 'GET') return route.fulfill({ json: [
            { ...access, ...first, toolId: first.id, grant: 'off' }, access,
        ] })
        assert.equal(route.request().method(), 'PUT')
        assert.ok(route.request().url().endsWith('/tools/' + second.id))
        assert.deepEqual(route.request().postDataJSON(), { grant: 'ask' })
        saves++
        access.grant = 'ask'
        return route.fulfill({ json: access })
    })
    await field('Search tools').fill('copy')
    await button('Sample copy').click()
    await button('Review bot access').press('Enter')
    await field('Find a bot').fill('sample')
    await button('Sample bot 1844').click()
    await checkLayouts(page, text('Saved as off'))
    await button('Ask').press('Space')
    await button('Back to bot selection').click()
    await button('Keep editing').press('Enter')
    assert.equal(saves, 0)
    await button('Save tool access').click()
    await text('Saved as ask').waitFor()
    assert.equal(saves, 1)
    await button('Back to bot selection').click()
    assert.equal(await field('Find a bot').inputValue(), 'sample')
    await button('Back to tool').click()
    await button('Back to tools').click()
    assert.equal(await field('Search tools').inputValue(), 'copy')
    await field('Search tools').fill('')
    for (let i = 0; i < 2; i++) {
        await button('Sample search').click()
        await text('Previous sample description').waitFor()
        await button('Accept change').press('Enter')
        await page.getByRole('dialog').getByText('Accept for every bot in this space?').waitFor()
        if (!i) {
            await page.keyboard.press('Escape')
            await button('Accept change').press('Space')
        }
        await button('Confirm for all bots').click()
        if (!i) await page.getByRole('alert').waitFor()
    }
    await text('Definition accepted for all bots.').waitFor()
    tools = [first, second].map(tool => ({
        ...tool, needsReview: true, definitionHash: 'sample-' + tool.id,
        serverHint: 'destructive', reviewed: { title: tool.title, description: tool.description,
            inputSchema: tool.inputSchema, serverHint: 'read_only' },
    }))
    await button('All connections').click()
    await button(name).click()
    await field('Search tools').fill('copy')
    await button('Review tool changes').press('Enter')
    const dialog = page.getByRole('dialog')
    await checkLayouts(page, dialog.getByText('Review tool changes', { exact: true }))
    await button('Sample search, Read-only → Potentially destructive').click()
    await text('Server safety hint — Read-only').waitFor()
    await button('Cancel').click()
    assert.equal(batches, 0)
    await button('Review tool changes').click()
    await button('Accept all changes').press('Enter')
    await dialog.getByRole('alert').waitFor()
    assert.equal(batches, 1)
    await dialog.getByRole('button', { name: 'Try again' }).click()
    await button('Accept all changes').click()
    await dialog.waitFor({ state: 'hidden' })
    await button('Sample copy').waitFor()
    assert.equal(await button('Review tool changes').count(), 0)
    assert.equal(batches, 2)
    assert.equal(saves, 1)
    await button('Remove connection').click()
    await button('Cancel').press('Enter')
    assert.equal(removals, 0)
    await button('Remove connection').click()
    await button('Confirm removal').press('Space')
    await text('No tool servers connected').waitFor()
    assert.equal(removals, 1)
    assert.equal(refreshes, 3)

    await button('Add tool server').press('Space')
    await field('Connection name').fill(name)
    await field('MCP server address').fill(url)
    await button('Sign in').click()
    await button('Who signs in?, One shared account').press('Enter')
    await button('Sample bot 1844, sample, Off').press('Enter')
    await button('Save connection').click()
    await button('Sign in for everyone').waitFor()
    await text('Connection saved. Bot access is pending until tools are discovered and you save access.').waitFor()
    assert.equal(await button('Save bot access').count(), 0)
    assert.equal(saves, 1)
    await button('All connections').click()
    await button('Discard draft').press('Space')
    member = true
    server.signIn = 'needs_reconnect'
    await open()
    await button(name).click()
    await text('Ask a space admin to sign in for everyone.').waitFor()
    assert.equal(await button('Sign in for everyone').count(), 0)
    server.signInScope = 'per_user'
    await button('All connections').click()
    await button(name).waitFor()
    assert.equal(await button('Add tool server').count(), 0)
    await button(name).press('Enter')
    assert.equal(await button('Edit connection').count(), 0)
    assert.equal(await button('Remove connection').count(), 0)
    await button('Sign in').click()
    await page.getByRole('alert').waitFor()
    await button('Sign in').press('Enter')
    await checkLayouts(page, text('signin.example.test'))
    await context.route('https://signin.example.test/**', (route) => route.fulfill({ status: 204 }), { times: 1 })
    const opened = context.waitForEvent('request', request => request.url() === 'https://signin.example.test/authorize')
    await button('Continue in browser').press('Enter')
    await opened
    await button('Check sign-in').click()
    await text('Sign-in didn’t finish. Start again.').waitFor()
    await button('Sign in').click()
    await context.route('https://signin.example.test/**', (route) => {
        server.signIn = 'signed_in'
        server.status = 'ready'
        tools = [first]
        return route.fulfill({ status: 302, headers: { location: origin + '/?tool-sign-in=connected&connection=' + id } })
    })
    await button('Continue in browser').click()
    await button('Sample search').waitFor()
    await text('Signed in with your account').waitFor()
    assert.equal(await button('Refresh tools').count(), 0)
    assert.equal(await text('Bot access').count(), 0)
    await button('Remove sign-in').click()
    await button('Confirm removal').press('Enter')
    await button('Sign in').waitFor()
    assert.deepEqual(errors, [])
    await page.close()
}
