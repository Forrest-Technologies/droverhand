// Loopback sample session. Route the configured preview site entirely inside Chromium.
import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'

export async function checkFileExperience(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            try {
                await check(await context.newPage(), origin, width, colorScheme)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, origin, width, mode) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', () => errors.push('Page error'))
    const button = name => page.getByRole('button', { name, exact: true, disabled: false })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const text = words => page.getByText(words, { exact: true })
    const fit = async words => {
        await text(words).waitFor()
        assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button],iframe')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })), words)
    }
    const space = randomUUID()
    const base = '/api/spaces/' + space
    const bot = { id: randomUUID(), name: 'Sample guide', handle: 'sample-guide', status: 'ready', model: 'sample' }
    const createdAt = '2026-12-19T11:00:00Z'
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, lastActivityAt: createdAt }
    const root = '/threads/' + thread.id
    const bytes = Buffer.from('%PDF-1.4\nSample original')
    const pdf = { id: randomUUID(), name: 'Sample ' + 'trip itinerary '.repeat(10) + 'map.pdf',
        contentType: 'application/pdf', size: bytes.length, kind: 'other' }
    const html = { id: randomUUID(), name: 'Sample overview.html', contentType: 'text/html', kind: 'text', size: 512 }
    const message = { id: randomUUID(), role: 'assistant', createdAt, position: 1,
        parts: [{ kind: 'text', text: 'Here are the sample route notes.' }, { kind: 'file', file: pdf }, { kind: 'file', file: html }] }
    const site = 'https://sample-preview.invalid'
    const unsupported = width === 1280 && mode === 'light'
    const configured = mode === 'dark'
    const grant = randomBytes(32).toString('hex')
    const late = randomBytes(32).toString('hex')
    const delayed = Promise.withResolvers()
    const loading = Promise.withResolvers()
    const release = Promise.withResolvers()
    const uploads = []
    let downloads = 0, reads = 0, grants = 0, frames = 0
    let original
    if (unsupported) await page.addInitScript(() => { delete HTMLIFrameElement.prototype.credentialless })
    if (configured) {
        // Mirror http.py with a single configured preview origin. Keep every other directive intact.
        await page.route(origin + '/', async route => {
            const response = await route.fetch()
            const headers = response.headers()
            assert.ok(headers['content-security-policy'].endsWith("frame-src 'none'"))
            headers['content-security-policy'] = headers['content-security-policy'].replace(/frame-src 'none'$/, 'frame-src ' + site)
            return route.fulfill({ response, headers })
        })
    }
    await page.route(site + '/**', async route => {
        const req = route.request()
        const headers = await req.allHeaders()
        frames++
        if (req.url() !== site + '/preview/file?grant=' + grant || headers.cookie || headers.authorization ||
            headers.referer || headers['x-xsrf-token'] || req.resourceType() !== 'document') errors.push('Unsafe preview request')
        return route.fulfill({ contentType: 'text/html', body: '<p>Sample isolated overview</p>',
            headers: { 'Content-Security-Policy': "default-src 'none'; sandbox; frame-ancestors " + origin } })
    })
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        original = session.spaces[0].id
        session.spaces[0].id = space
        return route.fulfill({ json: session })
    })
    await page.route('**' + base + '/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        const path = url.pathname.slice(base.length)
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '/bots') return reply([bot])
        if (path === '/threads') return reply([thread])
        if (path === root || path.endsWith('/main-thread')) return reply(thread)
        if (path === root + '/messages/page') return reply({ messages: [message], hasEarlier: false })
        if (path === root + '/seen') return route.fulfill({ status: 204 })
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path === '/files/' + pdf.id + '/native-preview') {
            reads++
            if (reads === 1) return reply({ title: 'Sample failure' }, 503)
            if (reads > 2) return reply({
                refusal: width === 360 ? 0 : 'tooComplex',
                pages: [{ number: 1, text: 'Sample refused page' }],
            })
            await loading.promise
            return reply({ pages: [{ number: 1, text: 'Leave from the north gate.' }, { number: 2, text: 'Meet at the lodge.' },
                { number: 3, text: '', image: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=' }] })
        }
        if (path === '/files/' + html.id + '/preview') {
            grants++
            if (grants === 2) {
                await delayed.promise
                return reply({ address: site + '/preview/file?grant=' + late, grant: late })
            }
            return reply(configured ? { address: site + '/preview/file?grant=' + grant, grant } :
                { problem: 'HTML preview is unavailable.', grant: null, address: null })
        }
        if (path === '/files/' + html.id + '/preview/revoke') {
            if (req.method() !== 'POST' || req.postDataJSON().grant !== (grants === 2 ? late : grant)) errors.push('Invalid revoke')
            return route.fulfill({ status: 204 })
        }
        if (path === '/files/rules') return reply({ maxFileBytes: 1024 })
        if (path === '/files/' + pdf.id && url.search === '?download=true') {
            const count = ++downloads
            if (count === 1) {
                await release.promise
            }
            if (count === 2) return reply({ title: 'Sample failure' }, 503)
            return route.fulfill({ body: bytes, contentType: pdf.contentType,
                headers: { 'content-disposition': 'attachment; filename="map.pdf"' } })
        }
        if (path === root + '/attachment-rules') return reply({
            maxFileBytes: 1024, maxFilesPerMessage: 3, modelReadsImages: true, hasSandbox: true,
        })
        if (path === root + '/files' && req.method() === 'POST') {
            const name = url.searchParams.get('name')
            const body = req.postDataBuffer()
            uploads.push([name, body.toString()])
            return reply({ id: randomUUID(), name, size: body.length, kind: 'text', contentType: 'text/plain' }, 201)
        }
        if (path.startsWith('/files/') && req.method() === 'DELETE') return route.fulfill({ status: 204 })
        if (path.startsWith('/files/')) errors.push('Unexpected file request')
        return route.continue({ url: req.url().replace(space, original) })
    })
    await page.goto(origin)
    if (width === 360) await page.getByRole('button', { name: /^Sample guide/ }).first().tap()
    await act('Open ' + pdf.name)
    await fit('Couldn’t load the preview. Try again or save the file.')
    await alternate('Try again')
    await fit('Loading preview…')
    loading.resolve()
    await fit('Leave from the north gate.')
    if (width === 360) {
        await page.emulateMedia({ reducedMotion: mode === 'light' ? 'reduce' : 'no-preference' })
        const session = await page.context().newCDPSession(page)
        async function swipe(from, dx, dy, to) {
            const box = await page.getByText('Page ' + from + ' of 3', { exact: true }).boundingBox()
            const x = box.x + box.width / 2 - dx / 2, y = box.y + box.height / 2
            await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
            await session.send('Input.dispatchTouchEvent', {
                type: 'touchMove', touchPoints: [{ x: x + dx, y: y + dy }],
            })
            await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
            await fit('Page ' + to + ' of 3')
        }
        await swipe(1, 70, 0, 1)
        await swipe(1, -15, 0, 1)
        await swipe(1, -5, 50, 1)
        await swipe(1, -70, 0, 2)
        await swipe(2, 70, 0, 1)
        await session.detach()
    }
    await act('Next page')
    await fit('Meet at the lodge.')
    await alternate('Next page')
    await page.getByRole('img', { name: 'Page 3 of 3' }).waitFor()
    await act('Previous page')
    await fit('Page 2 of 3')
    const saved = []
    page.on('download', item => saved.push(item))
    const pending = page.waitForRequest(req => req.url().endsWith(pdf.id + '?download=true'))
    await act('Save file')
    await pending
    await fit('Saving file…')
    await alternate('Cancel save')
    release.resolve()
    await fit('Save cancelled.')
    await alternate('Save file')
    await fit('Couldn’t save this file. Try saving again.')
    const download = page.waitForEvent('download')
    await act('Save file')
    const item = await download
    assert.equal(item.suggestedFilename(), 'map.pdf')
    assert.deepEqual(await readFile(await item.path()), bytes)
    await fit('Download started.')
    await alternate('Close file')
    await alternate('Open ' + pdf.name)
    await fit('This PDF can’t be previewed. Save the file to open it.')
    assert.equal(await text('Sample refused page').count(), 0)
    await act('Close file')
    await alternate('Open ' + html.name)
    if (configured) {
        const frame = page.locator('iframe')
        await frame.contentFrame().getByText('Sample isolated overview').waitFor()
        assert.ok(await frame.evaluate(node => node.credentialless && node.getAttribute('sandbox') === '' &&
            node.getAttribute('allow') === '' && node.referrerPolicy === 'no-referrer' && !node.contentDocument))
    } else {
        await fit(unsupported ? 'This device can’t preview HTML safely. Save the file to open it.' :
            'This server couldn’t provide an isolated HTML preview. Save the file to open it.')
    }
    await button('Save file').waitFor()
    const revoked = configured && page.waitForResponse(res => res.url().endsWith(html.id + '/preview/revoke'))
    await act('Close file')
    if (revoked) assert.equal((await revoked).status(), 204)
    assert.equal(grants, unsupported ? 0 : 1)
    if (configured) {
        const pendingGrant = page.waitForRequest(req => req.url().endsWith(html.id + '/preview'))
        await act('Open ' + html.name)
        await pendingGrant
        await fit('Loading preview…')
        await alternate('Close file')
        const cleanup = page.waitForResponse(res => res.url().endsWith(html.id + '/preview/revoke'))
        delayed.resolve()
        assert.equal((await cleanup).status(), 204)
        assert.equal(await page.locator('iframe').count(), 0)
    }
    assert.equal(frames, configured ? 1 : 0)
    const field = page.getByTestId('chat-composer')
    await field.fill('Keep this draft')
    await act('Open ' + html.name)
    await button('Close file').waitFor()
    await act('Close file')
    await field.waitFor()
    assert.equal(await field.inputValue(), 'Keep this draft')
    async function transfer(type, names) {
        return field.evaluate((node, { type, names }) => {
            const data = new DataTransfer()
            for (const name of names) data.items.add(new File(['Sample ' + name], name, { type: 'text/plain' }))
            if (!names.length) data.setData('text/plain', 'Sample plain text')
            const options = { bubbles: true, cancelable: true }
            const event = type === 'paste' ? new ClipboardEvent(type, { ...options, clipboardData: data }) :
                new DragEvent(type, { ...options, dataTransfer: data })
            return node.dispatchEvent(event)
        }, { type, names })
    }
    assert.ok(await transfer('paste', []))
    assert.equal(await transfer('dragover', ['sample.txt']), false)
    assert.equal(await transfer('drop', ['a.txt', 'b.txt']), false)
    await fit('Attach one file at a time.')
    for (const type of ['paste', 'drop']) {
        assert.equal(await transfer(type, [type + '.txt']), false)
        await button('Remove ' + type + '.txt').waitFor()
        assert.equal(await field.inputValue(), 'Keep this draft')
    }
    const cancelled = page.waitForEvent('filechooser')
    await act('Attach file')
    await (await cancelled).setFiles([])
    await button('Attach file').waitFor()
    const picker = page.waitForEvent('filechooser')
    await alternate('Attach file')
    await (await picker).setFiles({ name: 'picked.txt', mimeType: 'text/plain', buffer: Buffer.from('Sample picked.txt') })
    await button('Remove picked.txt').waitFor()
    assert.deepEqual(uploads, ['paste.txt', 'drop.txt', 'picked.txt'].map(name => [name, 'Sample ' + name]))
    await alternate('Remove picked.txt')
    await page.getByRole('button', { name: 'Remove picked.txt' }).waitFor({ state: 'hidden' })
    assert.equal(saved.length, 1)
    assert.deepEqual(errors, [])
}
