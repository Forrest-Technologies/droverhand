// Offline proof against the signed-in sample server. Never retain a value or record a request body.
import { openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'

const picture = JSON.parse(await readFile(new URL('../assets/characters.json', import.meta.url)))[0].Rest

export async function checkSandboxManagement(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            try {
                await check(await context.newPage(), origin, width)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, origin, width) {
    page.setDefaultTimeout(6000)
    let errors = 0
    page.on('pageerror', () => errors++)
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const other = name => width === 360 ? button(name).press('Space') : button(name).click()
    const field = label => page.getByLabel(label, { exact: true })
    const dialog = page.getByRole('dialog')
    async function fit(words) {
        const target = page.getByText(words).first()
        await target.waitFor()
        await target.scrollIntoViewIfNeeded()
        assert.ok(await page.evaluate(() => {
            const root = document.querySelector('[role=dialog]') ?? document.body
            return root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button],[role=switch],input,textarea')]
                .every(node => {
                    const box = node.getBoundingClientRect()
                    return !box.width || (box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
                })
        }), 'Sandbox controls fit at ' + width + ' for ' + words)
    }
    const space = randomUUID()
    const connection = randomUUID()
    const bot = {
        id: randomUUID(), name: 'Sample Scout', handle: 'sample-scout', status: 'active',
        descriptionForBots: 'Reports on trail conditions', instructions: 'Check trail conditions.', model: 'sample-planner', modelConnectionId: connection,
        modelSettings: { webSearch: 'off' }, memorySettings: { compaction: 'summarization' },
        avatar: { liveFace: false }, depth: 0, buildLimits: {}, runLimits: { maxSteps: 20 },
        sandboxPolicy: 'private', sandboxSharedWith: [],
        sandboxSettings: { network: 'off', allowedHosts: [], desktop: true, size: 'small' },
    }
    const status = {
        available: true, hasSandbox: true, state: 'running', desktop: true, desktopOffered: true,
        lastUsedAt: '2026-12-19T11:00:00Z', pauseKeepsProcesses: false, botWorking: true,
    }
    const variable = 'SAMPLE_' + 'TRAIL_'.repeat(9)
    const secret = {
        name: variable, id: randomUUID(), description: 'Sample access for trail maps. '.repeat(5),
        mode: 'brokered', hosts: ['maps.example.test'], allowInBody: false, allowInQuery: false,
        scope: 'bots', bots: [{ id: bot.id, name: bot.name }], createdAt: status.lastUsedAt,
    }
    const wait = Promise.withResolvers()
    let role = width === 360 ? 'admin' : 'owner'
    let originalSpace, reads = 0, commands = 0, frames = 0, inputs = 0, created = 0, replaced = 0
    let denied = 0, deleted = false, savedSize = false, valid = true
    const power = []
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        originalSpace = session.spaces[0].id
        Object.assign(session.spaces[0], { id: space, role })
        await route.fulfill({ json: session })
    })
    const target = '/bots/' + bot.id
    const sandbox = target + '/sandbox'
    const secrets = '/sandbox-secrets'
    await page.route('**/api/spaces/' + space + '/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        const path = url.pathname.split('/' + space)[1]
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '/bots') return reply([bot])
        if (path === '/threads') return reply([])
        if (path === '/git') return reply({ accounts: [], hosts: [] })
        if (path === target + '/git') return reply([{
            hostName: 'Sample host', host: 'sample', login: 'sample', access: 'read',
            repositories: ['sample/' + 'trail'.repeat(32)],
        }])
        if (path === sandbox + '/secrets') return reply(deleted && role !== 'member' ? [] : [{
            name: variable, from: 'bot', mode: 'brokered', description: secret.description, hosts: secret.hosts,
        }])
        if (role === 'member' && (path.startsWith(sandbox) || path.startsWith(secrets) || path === '/secrets')) {
            denied++
            return reply({}, 403)
        }
        if (path === sandbox) {
            if (++reads === 1) {
                await wait.promise
                return reply({}, 503)
            }
            return reply(status)
        }
        if (path === sandbox + '/commands') {
            valid &&= req.postDataJSON().command === 'pwd'
            if (++commands === 1) return reply({}, 409)
            return reply({ exitStatus: 1, stdout: 'sample/path/'.repeat(80), stderr: 'Sample failure',
                newSandbox: false, timedOut: false, truncated: true })
        }
        if (path === sandbox + '/screen') {
            valid &&= url.search === '?wake=false'
            frames++
            return route.fulfill({ contentType: 'image/png', body: Buffer.from(picture.split(',')[1], 'base64') })
        }
        if (path === sandbox + '/input') {
            valid &&= req.postDataJSON().kind === 'click'
            inputs++
            return route.fulfill({ status: 204 })
        }
        if (path.startsWith(sandbox + '/') && req.method() === 'POST') {
            const action = path.slice(sandbox.length + 1)
            power.push(action)
            status.state = action === 'pause' ? 'paused' : action === 'turn-off' ? 'none' : 'running'
            return reply(status)
        }
        if (path === secrets && req.method() === 'GET') return reply(created === 2 && !deleted ? [secret] : [])
        if (path === secrets) {
            const body = req.postDataJSON()
            valid &&= !!body.value && body.name === variable && body.botIds[0] === bot.id && body.hosts[0] === secret.hosts[0]
            return ++created === 1 ? reply({}, 422) : reply(secret, 201)
        }
        if (path === secrets + '/' + secret.id + '/history') {
            return reply([{ at: status.lastUsedAt, actorName: 'Sample admin', action: 'sandbox_secret.created' }])
        }
        if (path === secrets + '/' + secret.id + '/value') {
            valid &&= Object.keys(req.postDataJSON()).join() === 'value'
            return ++replaced === 1 ? reply({}, 503) : reply(secret)
        }
        if (path === secrets + '/' + secret.id && req.method() === 'DELETE') {
            deleted = true
            return route.fulfill({ status: 204 })
        }
        if (path === '/bot-defaults') return reply({ defaults: {
            memoryEnabled: false, memoryChangeable: true, sandboxChangeable: true, limitsChangeable: true,
        } })
        if (path === '/model-connections') return reply([
            { id: connection, name: 'Sample connection', status: 'ready', kind: 'sample', hasKey: false },
        ])
        if (path === '/approvals') return reply({ level: 'ask', inForce: 'ask', locked: false, available: ['ask'] })
        if (path.endsWith('/limits/options')) return reply({ maxSteps: 40 })
        if (path === target + '/tools') return reply([])
        if (path === sandbox + '/options') return reply({
            available: true, openNetwork: true, desktop: true, maxIdleMinutes: 60, maxCpu: 2,
            maxMemoryMb: 2048, customSize: true,
            sizes: [{ name: 'small', label: 'Small (1 core, 1 GB)', cpu: 1, memoryMb: 1024 }],
        })
        if (path === target + '/definition') {
            if (req.method() === 'PUT') {
                const next = req.postDataJSON().sandboxSettings
                savedSize = next?.size === 'custom' && next.cpu === 2 && next.memoryMb === 512 && next.desktop
                bot.sandboxSettings = next
            }
            return reply(bot)
        }
        return route.continue({ url: req.url().replace(space, originalSpace) })
    })
    async function open() {
        await page.goto(origin)
        await openMore(page)
        await act('Crew')
        await act('Sandbox for ' + bot.name)
    }
    await open()
    await fit('Checking sandbox')
    wait.resolve()
    await fit('Couldn’t check this sandbox')
    await other('Refresh sandbox')
    await fit('The bot has an active run.')
    await act('Rebuild')
    await dialog.waitFor()
    await fit('Files are lost even if creation fails.')
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(power, [])
    for (const name of ['Pause', 'Resume', 'Restart', 'Turn off', 'Rebuild']) {
        await act(name)
        await other('Confirm ' + name.toLowerCase())
        await button('Rebuild').waitFor()
    }
    assert.deepEqual(power, ['pause', 'resume', 'restart', 'turn-off', 'rebuild'])
    await field('Shell command').fill('pwd')
    await act('Run command')
    await fit('The command may have run.')
    assert.equal(commands, 1)
    await act('Refresh sandbox')
    await field('Shell command').fill('pwd')
    await other('Run command')
    await fit('Sample failure')
    await fit('The server cut this output short.')
    await act('View screen')
    await fit('View only')
    await act('Enable input')
    await field('Target X').fill('130')
    await field('Target Y').fill('80')
    await act('Click selected point')
    await field('Target X').waitFor()
    assert.equal(frames, 2)
    assert.equal(inputs, 1)
    await other('Back to console')
    await act('Git and secrets')
    await fit('Sample host / sample')
    await fit(variable)
    await act('Manage space secrets')
    await fit('No sandbox secrets in this space.')
    await act('Add secret')
    await field('Variable name').fill(variable)
    await act('Delivery, Raw value')
    await fit('Confirm raw access')
    assert.equal(await field('Secret value').count(), 0)
    await act('Delivery, Brokered')
    await field('Allowed hosts').fill('maps.example.test')
    const masked = field('Secret value')
    async function provide(action) {
        assert.equal(await masked.getAttribute('type'), 'password')
        assert.equal(await masked.inputValue() === '', true)
        await masked.fill(randomUUID()).catch(() => { throw new Error('Masked input failed.') })
        await act(action)
    }
    await provide('Save secret')
    await fit('Couldn’t confirm the change')
    assert.equal(await field('Variable name').inputValue(), variable)
    assert.equal(await field('Allowed hosts').inputValue(), 'maps.example.test')
    await provide('Save secret')
    await fit('Secret saved.')
    const chooseSecret = () => act(new RegExp('^' + variable + ','))
    await chooseSecret()
    await fit('Sample admin')
    await act('Replace value')
    await provide('Replace value')
    await fit('Couldn’t confirm the change')
    await provide('Replace value')
    await fit('Secret saved.')
    await chooseSecret()
    await act('Delete secret')
    await fit('permanently deletes')
    await other('Confirm deletion')
    await fit('Secret deleted.')
    await act('Close sandbox secrets')
    assert.ok(deleted && valid && created === 2 && replaced === 2)
    await act('Sandbox settings')
    await fit('Sandbox size')
    await act('Sandbox size, Custom')
    await field('CPU cores').fill('3')
    await fit('at most 2 cores')
    await field('CPU cores').fill('2')
    await field('Memory in MB').fill('512')
    await act('Save')
    await button('Sandbox for ' + bot.name).waitFor()
    assert.ok(savedSize)
    await act('Sandbox for ' + bot.name)
    await button('Sandbox settings').waitFor()
    await act('Git and secrets')
    await act('Manage Git accounts')
    await page.getByText('Git accounts', { exact: true }).first().waitFor()
    await fit('Git accounts')
    role = 'member'
    await open()
    await fit('Only space owners and admins')
    await fit(variable)
    await fit('Read only')
    for (const action of ['Manage space secrets', 'Manage Git accounts', 'Run command', 'Rebuild', 'View screen']) {
        assert.equal(await button(action).count(), 0)
    }
    assert.equal(denied, 0)
    assert.equal(errors, 0)
}
