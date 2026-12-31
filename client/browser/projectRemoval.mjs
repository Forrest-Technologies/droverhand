// Loopback Projects proof using the signed-in sample browser session.
import { openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'

export async function checkProjectRemoval(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, viewport: { width, height: 800 },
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
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    const dialog = page.getByRole('dialog')
    const act = name => width === 360 ? button(name).click() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const text = words => page.getByText(words, { exact: true })
    async function fit(words) {
        await text(words).first().waitFor()
        assert.ok(await page.evaluate(() => {
            const root = document.querySelector('[role=dialog]') ?? document.body
            return root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button]')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })
        }), 'Project controls should fit at ' + width + ' for ' + words)
    }
    const space = randomUUID()
    const base = '/api/spaces/' + space
    const project = {
        id: randomUUID(), name: 'Sample field survey', description: 'Survey notes and maps',
        instructions: 'Check trail reports.',
    }
    const other = { ...project, id: randomUUID(), name: 'Sample field survey archive' }
    const path = '/projects/' + project.id
    const bytes = Buffer.from([0, 255, 16, 32, 10, 65, 128])
    const file = {
        id: randomUUID(), name: 'Sample survey.bin', size: bytes.length,
        kind: 'file', contentType: 'application/octet-stream',
    }
    const pdf = { ...file, id: randomUUID(), name: 'Sample field notes.pdf', kind: 'other', contentType: 'application/pdf' }
    const long = { ...file, id: randomUUID(), name: 'Sample-' + 'survey'.repeat(26) + '.bin' }
    const target = path + '/files/' + file.id
    const chat = {
        id: randomUUID(), botId: 'bot-sample-1844', title: 'Sample trail conditions',
        lastActivityAt: '2026-12-19T11:00:00Z', projectId: project.id,
    }
    const loading = Promise.withResolvers()
    const refreshing = Promise.withResolvers()
    let fileLists = 0
    const waiting = Promise.withResolvers()
    const deleting = Promise.withResolvers()
    const writes = []
    const downloads = []
    page.on('download', download => downloads.push(download))
    let originalSpace
    let role = width === 360 ? 'admin' : 'owner'
    let files = [file, long]
    let projects = [project, other]
    let reads = 0
    let failList = false
    let stale = false
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        originalSpace = session.spaces[0].id
        Object.assign(session.spaces[0], { role, id: space })
        await route.fulfill({ json: session })
    })
    await page.route('**' + base + '/**', async route => {
        const request = route.request()
        const url = new URL(request.url())
        const suffix = url.pathname.slice(base.length)
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (request.method() === 'DELETE') {
            writes.push(suffix)
            if (writes.length === 1) return reply({ title: 'Sample file is in use.' }, 409)
            if (suffix === target) {
                await deleting.promise
                files = files.filter(entry => entry.id !== file.id)
            } else if (writes.length === 3) {
                return reply({ title: 'Sample removal refused.' }, 403)
            } else {
                projects = [other]
                delete chat.projectId
                failList = true
            }
            return route.fulfill({ status: 204 })
        }
        if (suffix === '/threads') {
            const response = await route.fetch({ url: request.url().replace(space, originalSpace) })
            return reply([...(await response.json()), chat])
        }
        if (suffix === '/projects') {
            if (failList) {
                failList = false
                return reply({ title: 'Sample refresh failed.' }, 503)
            }
            return reply(projects)
        }
        if (suffix === path) return reply(stale ? other : project)
        if (suffix === path + '/threads') return reply([chat])
        if (suffix === path + '/files') {
            await loading.promise
            if (++fileLists === 2) await refreshing.promise
            return reply(files.map(file => ({ file, uploadedAt: chat.lastActivityAt, projectId: project.id })))
        }
        if (suffix === '/files/' + file.id + '/native-preview') return reply({ refusal: 'unsupported' })
        if (suffix === '/files/' + pdf.id + '/native-preview') {
            assert.equal(role, 'member')
            return reply({ pages: [{ number: 1, text: 'Sample field notes', image: null }] })
        }
        if (suffix === '/files/rules') return reply({ maxFileBytes: 4096 })
        if (suffix === target && url.search === '?download=true') {
            reads++
            if (reads === 1) return reply({ title: 'Sample download unavailable.' }, 503)
            if (reads === 2) await waiting.promise
            return route.fulfill({ body: bytes, contentType: file.contentType,
                headers: { 'Content-Disposition': 'attachment; filename="Sample export.bin"' } })
        }
        return route.continue({ url: request.url().replace(space, originalSpace) })
    })
    async function open() {
        await page.goto(origin)
        await page.getByRole('button', { name: /^Sample trail conditions,/ }).waitFor()
        await openMore(page)
        await act('Projects')
        await act(project.name)
        await act('Project files')
    }
    async function download() {
        const saved = page.waitForEvent('download')
        await act('Download ' + file.name)
        const result = await saved
        assert.equal(result.suggestedFilename(), 'Sample export.bin')
        assert.deepEqual(await readFile(await result.path()), bytes)
        await text('Saved Sample export.bin.').waitFor()
    }
    await open()
    await page.getByLabel('Loading project').waitFor()
    assert.equal(await button('Remove ' + file.name).count(), 0)
    loading.resolve()
    await fit(long.name)
    await act('Download ' + file.name)
    await fit('Sample download unavailable.')
    const transfer = page.waitForRequest(request => request.url().endsWith(target + '?download=true'))
    await alternate('Download ' + file.name)
    await transfer
    await act('Cancel download of ' + file.name)
    await fit('Download cancelled.')
    waiting.resolve()
    await button('Download ' + file.name).waitFor()
    await download()
    assert.equal(reads, 3)
    assert.equal(downloads.length, 1)
    await act(file.name)
    await fit('A preview isn’t available. Download the file to open it.')
    await download()
    await alternate('Close file')
    await act('Remove ' + long.name)
    await fit('Remove “' + long.name + '”?')
    assert.match(await dialog.innerText(), /Sample field survey/)
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(writes, [])
    await alternate('Remove ' + file.name)
    await fit('Remove “' + file.name + '”?')
    await act('Remove file')
    await page.getByText(/Sample file is in use/).waitFor()
    await button(file.name).waitFor()
    assert.deepEqual(writes, [target])
    await act('Refresh project')
    await fit('Refreshing project…')
    assert.ok(await button(file.name).isVisible())
    assert.ok(await button('Remove ' + file.name).isDisabled())
    assert.ok(await button('Download ' + file.name).isDisabled())
    refreshing.resolve()
    await button('Refresh project').waitFor()
    await act('Remove ' + file.name)
    await alternate('Remove file')
    await fit('Waiting for the server…')
    assert.ok(await button('Remove file').isDisabled())
    await page.keyboard.press('Escape')
    assert.ok(await dialog.isVisible())
    deleting.resolve()
    await text('Removed ' + file.name + '.').waitFor()
    assert.equal(await button(file.name).count(), 0)
    await button(long.name).waitFor()
    await button('Chats').nth(width === 360 ? 0 : 1).click()
    await button(chat.title).waitFor()
    await act('Details')
    await fit('Remove project')
    await act('Remove project')
    await fit('Remove “' + project.name + '”?')
    assert.match(await dialog.innerText(), /Conversations stay.*project files.*sandbox secrets/s)
    await alternate('Cancel')
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(writes, [target, target])
    await alternate('Remove project')
    const confirm = dialog.getByRole('button', { name: 'Remove project', exact: true })
    await confirm.press('Enter')
    await page.getByText(/Sample removal refused/).waitFor()
    await act('Refresh project')
    await button('Refresh project').waitFor()
    await act('Remove project')
    await confirm.click()
    await page.getByRole('alert').waitFor()
    await fit('Removed “' + project.name + '”. Conversations were kept.')
    assert.equal(await button(project.name).count(), 0)
    await button(other.name).waitFor()
    await act('Refresh')
    await page.getByRole('alert').waitFor({ state: 'hidden' })
    await button(other.name).waitFor()
    if (width === 360) await act('Chats')
    await page.getByRole('button', { name: /^Sample trail conditions,/ }).waitFor()
    assert.deepEqual(writes, [target, target, path, path])

    role = 'member'
    projects = [project]
    files = [file, pdf]
    await open()
    await fit(file.name)
    await act(pdf.name)
    await fit('Sample field notes')
    assert.equal(await button('Save file').count(), 0)
    await button('Download ' + pdf.name).waitFor()
    await alternate('Close file')
    assert.equal(await button('Upload file').count(), 0)
    assert.equal(await button('Remove ' + file.name).count(), 0)
    await download()
    await act('Details')
    await text(project.instructions).waitFor()
    assert.equal(await button('Edit project').count(), 0)
    assert.equal(await button('Remove project').count(), 0)
    files = []
    await act('Refresh project')
    await act('Project files')
    await fit('No shared files.')
    stale = true
    await act('Refresh project')
    await fit('The project changed. Refresh Projects.')
    assert.equal(await button('Download ' + file.name).count(), 0)
    await act('All projects')
    await button(project.name).waitFor()
    assert.deepEqual(writes, [target, target, path, path])
    assert.equal(downloads.length, 3)
    assert.deepEqual(errors, [])
}
