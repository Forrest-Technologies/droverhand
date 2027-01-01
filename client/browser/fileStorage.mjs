// Space settings, Storage, through the real app with labeled sample answers. Run after npm run browser,
// or pass the shared proof's build directory. Set DROVER_STORAGE_SHOTS to a directory to keep captures.
import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

export async function checkFileStorage(browser, out = fileURLToPath(new URL('../dist/browser/', import.meta.url))) {
    const policy = await contentSecurityPolicy()
    for (const width of [360, 1280]) for (const colorScheme of ['dark', 'light']) {
        const context = await browser.newContext({
            colorScheme, viewport: { width, height: 800 }, hasTouch: width === 360, reducedMotion: 'reduce',
        })
        try {
            await check(await context.newPage(), width, colorScheme, out, policy)
        } finally {
            await context.close()
        }
    }
}

async function check(page, width, theme, out, policy) {
    page.setDefaultTimeout(5500)
    const origin = 'https://sample.example.test'
    const errors = []
    const writes = []
    const empty = { bucket: '', region: '', account: '', container: '', endpoint: '', username: '' }
    const space = { id: randomUUID(), role: 'owner', kind: 'team', name: 'Sample team', slug: 'sample' }
    const second = { id: randomUUID(), role: 'member', kind: 'team', name: 'Sample second space', slug: 'second' }
    const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space, second] }
    const secret = 'Sample' + randomBytes(12).toString('hex')
    const key = 'SAMPLE' + randomBytes(6).toString('hex').toUpperCase()
    let current = { kind: 'local', ...empty }
    let reads = 0
    let failRead = true
    let answers = []
    const hold = Promise.withResolvers()
    let holding = true
    // The last answer the sample server gives: 'lost' keeps a save and drops the reply, 'dropped' drops both.
    const keep = body => {
        current = { ...empty, ...body }
        delete current.secret
        delete current.accessKey
    }
    page.on('pageerror', error => errors.push(error.message))
    page.on('console', message => {
        if (message.text().includes(secret)) errors.push('A credential reached the console')
    })
    await page.route('**/*', async route => {
        const request = route.request()
        const url = new URL(request.url())
        const name = url.pathname
        if (url.origin !== origin) return route.abort()
        if (request.url().includes(secret) || request.url().includes(key)) errors.push('A credential reached an address')
        if (request.isNavigationRequest() || shellFiles.includes(name.slice(1))) return route.fulfill({
            path: path.join(out, request.isNavigationRequest() ? 'index.html' : name.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (name === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (name === '/api/session') return reply(user)
        if (name === '/api/setup' || name === '/api/memory-models' || name === '/api/account/appearance') return reply({}, 404)
        const storage = '/api/spaces/' + space.id + '/file-storage'
        if (name === storage && request.method() === 'GET') {
            reads++
            if (failRead) return reply({}, 503)
            return reply(current)
        }
        if (name === storage || name === storage + '/test') {
            const body = request.postDataJSON()
            writes.push([request.method(), body])
            if (holding) await hold.promise
            const status = answers.shift() ?? (request.method() === 'POST' ? 204 : 200)
            if (status === 'dropped') return route.abort()
            if (status === 'lost') {
                keep(body)
                return route.abort()
            }
            if (status === 204) return route.fulfill({ status })
            if (status !== 200) return reply({ title: 'Server echo ' + secret }, status)
            keep(body)
            return reply(current)
        }
        if (name.endsWith('/stream')) return route.fulfill({ status: 200, contentType: 'text/event-stream', body: ': sample\n\n' })
        if (name.endsWith('/voice/options')) return reply({ listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} })
        return reply([])
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const enabled = name => button(name).and(page.locator(':not([aria-disabled="true"])'))
    const act = name => width === 360 ? enabled(name).tap() : enabled(name).press('Enter')
    const provider = name => act('Keep new files in, ' + name)
    const text = words => page.getByText(words, { exact: true }).first().waitFor()
    const field = label => page.getByLabel(label, { exact: true })
    const disabled = async name => assert.equal(await button(name).getAttribute('aria-disabled'), 'true', name)
    const capture = async state => {
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...(document.querySelector('[role=dialog]') ?? document.body).querySelectorAll('[role=button],input')]
                .every(node => {
                    const box = node.getBoundingClientRect()
                    return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
                })), state + ' must fit at ' + width)
        if (process.env.DROVER_STORAGE_SHOTS) {
            await fs.mkdir(process.env.DROVER_STORAGE_SHOTS, { recursive: true })
            await page.screenshot({
                path: path.join(process.env.DROVER_STORAGE_SHOTS, width + '-' + theme + '-' + state + '.png'),
            })
        }
    }
    const card = page.getByTestId('CurrentStorage')
    const shows = async (...words) => {
        for (const value of words) await card.getByText(value, { exact: true }).waitFor()
    }
    // A finished operation must leave its words on the screen and under the keyboard.
    const landed = words => page.waitForFunction(value => {
        const focused = document.activeElement
        if (!focused?.textContent.includes(value)) return false
        const box = focused.getBoundingClientRect()
        return box.height > 0 && box.top >= 0 && box.bottom <= innerHeight
    }, words)
    const kept = () => page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, history.state, location.href]))

    await page.goto(origin + '/settings')
    await button('Storage').scrollIntoViewIfNeeded()
    await capture('settings')
    await act('Storage')
    await page.waitForURL(origin + '/settings/storage')
    await text('Storage is unavailable. Check the details and the provider, then try again.')
    await capture('load-failed')
    failRead = false
    await act('Try again')
    await shows('Current storage', 'This server')
    await disabled('Save')
    await capture('local')

    await provider('Amazon S3')
    await disabled('Test connection')
    await field('Bucket').fill('Sample_Bucket')
    await page.getByRole('alert').first().waitFor()
    await field('Bucket').fill('sample-files')
    await field('Region').fill('us-east-1')
    await field('Access key ID').fill(key)
    await field('Secret access key').fill(secret)
    for (const label of ['Access key ID', 'Secret access key']) {
        assert.equal(await field(label).getAttribute('type'), 'password', label)
    }
    await provider('Azure Blob Storage')
    assert.equal(await field('Storage account key').inputValue(), '')
    await provider('Amazon S3')
    assert.equal(await field('Secret access key').inputValue(), '')
    await field('Bucket').fill('sample-files')
    await field('Region').fill('us-east-1')
    await field('Access key ID').fill(key)
    await field('Secret access key').fill(secret)
    await capture('provider')

    await act('Test connection')
    await text('Testing connection…')
    for (const name of ['Save', 'Test connection', 'Close storage']) await disabled(name)
    await page.keyboard.press('Escape')
    await text('Testing connection…')
    await capture('testing')
    holding = false
    hold.resolve()
    await text('Connection works. Enter the credentials again to save. Saving tests them once more.')
    assert.equal(await field('Access key ID').inputValue(), '')
    assert.equal(await field('Secret access key').inputValue(), '')
    assert.equal(await field('Bucket').inputValue(), 'sample-files')
    await disabled('Save')
    await landed('Connection works.')
    await capture('tested')

    const enter = async () => {
        await field('Access key ID').fill(key)
        await field('Secret access key').fill(secret)
    }
    await enter()
    answers = [503]
    await act('Save')
    await text('Storage is unavailable. Check the details and the provider, then try again.')
    assert.equal(current.kind, 'local')
    await shows('Current storage', 'This server')
    await landed('Storage is unavailable.')
    assert.equal(await page.getByText('Server echo', { exact: false }).count(), 0)
    assert.equal(await field('Secret access key').inputValue(), secret)
    await capture('save-failed')
    answers = [400]
    await act('Test connection')
    await page.getByText('The server didn’t accept these details.', { exact: false }).first().waitFor()
    answers = [403]
    await act('Test connection')
    await text('Only owners and admins of this space can manage storage.')
    for (const label of ['Access key ID', 'Secret access key']) {
        assert.equal(await field(label).inputValue(), '', label)
        assert.equal(await field(label).isEditable(), false, label)
    }
    await field('Bucket').fill('other-files')
    for (const name of ['Test connection', 'Save']) await disabled(name)
    await text('Only owners and admins of this space can manage storage.')
    await capture('denied')
    await act('Check again')
    await text('Storage read again.')
    await landed('Storage read again.')
    assert.equal(await field('Bucket').inputValue(), 'other-files')

    // No answer, and the read after it fails too.
    const unsure = 'Couldn’t confirm the save. Choose Check again before retrying.'
    await field('Bucket').fill('sample-files')
    await enter()
    answers = ['dropped']
    failRead = true
    await act('Save')
    await text(unsure)
    await shows('Last read storage, unconfirmed', 'This server')
    await landed(unsure)
    await capture('unconfirmed')
    await act('Check again')
    await text('Storage is unavailable. Check the details and the provider, then try again.')
    await shows('Last read storage, unconfirmed')
    assert.equal(await field('Secret access key').inputValue(), secret)
    failRead = false
    await act('Check again')
    await text('Storage read again. This can’t show whether new credentials were saved.')
    await shows('Current storage', 'This server')
    assert.equal(await field('Secret access key').inputValue(), secret)
    assert.equal(await button('Check again').count(), 0)

    // A server error is no answer either, even when the read after it succeeds.
    answers = [500]
    const before = reads
    await act('Save')
    await text(unsure)
    await shows('Last read storage, unconfirmed', 'This server')
    assert.equal(reads, before + 1)

    // The server kept the change and the reply was lost.
    answers = ['lost']
    await act('Save')
    await shows('Last read storage, unconfirmed', 'Amazon S3')
    assert.equal(await field('Secret access key').inputValue(), secret)
    await capture('lost-reply')
    current = { kind: 'local', ...empty }
    await act('Check again')
    await shows('Current storage', 'This server')

    await act('Close storage')
    await text('Discard this draft?')
    await act('Keep editing')
    assert.equal(await field('Secret access key').inputValue(), secret)
    await act('Close storage')
    await act('Discard draft')
    await page.waitForURL(origin + '/settings')
    await act('Storage')
    await provider('Amazon S3')
    assert.equal(await field('Secret access key').inputValue(), '')
    assert.equal(await field('Bucket').inputValue(), '')

    await field('Bucket').fill('sample-files')
    await field('Region').fill('us-east-1')
    await enter()
    const saved = reads
    await act('Save')
    await text('Storage saved.')
    await landed('Storage saved.')
    assert.equal(reads, saved + 1)
    await shows('Current storage', 'Amazon S3', 'sample-files')
    assert.equal(await field('Access key ID').inputValue(), '')
    assert.equal(await field('Secret access key').inputValue(), '')
    assert.deepEqual(writes.at(-1), ['PUT', {
        kind: 's3', bucket: 'sample-files', region: 'us-east-1', accessKey: key, secret,
    }])
    await capture('saved')

    await provider('WebDAV')
    await field('Collection address').fill('https://files.example.test/' + 'long-collection-name/'.repeat(8))
    await field('Username').fill('sample')
    await field('App password').fill(secret)
    await capture('webdav')
    assert.ok(!(await kept()).includes(secret))
    assert.ok(!(await kept()).includes(key))
    await act('Reset changes')
    assert.equal(await field('Secret access key').inputValue(), '')

    // An admin, not only the owner, moves the space to Azure and then to WebDAV.
    space.role = 'admin'
    await page.reload()
    const accountKey = randomBytes(32).toString('base64')
    const remotes = [
        ['Azure Blob Storage', { kind: 'azure', account: 'samplefiles', container: 'sample-files', secret: accountKey },
            { 'Storage account': 'account', Container: 'container', 'Storage account key': 'secret' }],
        ['WebDAV', { kind: 'webdav', endpoint: 'https://files.example.test/team/', username: 'sample', secret },
            { 'Collection address': 'endpoint', Username: 'username', 'App password': 'secret' }],
    ]
    for (const [name, body, labels] of remotes) {
        await provider(name)
        const fill = async () => {
            for (const [label, entry] of Object.entries(labels)) await field(label).fill(body[entry])
        }
        await fill()
        await act('Test connection')
        await landed('Connection works.')
        assert.deepEqual(writes.at(-1), ['POST', body])
        await fill()
        await act('Save')
        await landed('Storage saved.')
        assert.deepEqual(writes.at(-1), ['PUT', body])
        await shows('Current storage', name)
    }
    await capture('replace-credentials')
    await provider('Amazon S3')
    await field('Bucket').fill('sample-files')
    await field('Region').fill('us-east-1')

    // Leaving for another space removes the draft with the screen.
    await enter()
    await page.goBack()
    await text('Discard this draft?')
    await act('Discard draft')
    await act('Sample second space')
    await act('Settings')
    assert.equal(await button('Storage').count(), 0)
    // A reload opens the first space again, so this person is now only a member of it.
    space.role = 'member'
    const asked = reads
    await page.goto(origin + '/settings/storage')
    await button('Settings').first().waitFor()
    assert.equal(await card.count(), 0)
    assert.equal(reads, asked)
    assert.ok(!(await kept()).includes(secret))
    assert.deepEqual(errors, [])
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkFileStorage(browser)
        console.log('Storage settings checks passed.')
    } finally {
        await browser.close()
    }
}
