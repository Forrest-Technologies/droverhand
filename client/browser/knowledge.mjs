// Exercises knowledge pages, the search card and the settings of search by meaning with a sample server.
// Set DROVER_SKILL_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { within } from './findHost.mjs'
import { knowledgeHost } from './knowledgeHost.mjs'
import { chromiumPath, loadPlaywright, openMore } from './playwright.mjs'
import { everySize } from './skillHost.mjs'

export const checkKnowledge = (browser, out) => within(420, 'The knowledge check', async () => {
    for (const exercise of [reading, writing, takingBack, bringingIn, links, sharing, states, inConversation, settings])
        await everySize(browser, checked(exercise), out)
})

/** One part of the check in one window. `serve` may answer a request before the sample does. */
function checked(exercise) {
    return async (page, size) => {
        const given = { serve: () => undefined }
        const host = await knowledgeHost(page, size, request => given.serve(request))
        const go = name => page.getByRole('heading', { name, exact: true })
        const row = name => page.getByRole('treeitem', { name })
        const tools = {
            ...host, given, go, row, page,
            /** Presses with a finger in the narrow window and with a pointer in the wide one. */
            press: target => host.narrow ? target.tap() : target.click(),
            link: name => page.getByRole('link', { name, exact: true }),
            async menu(item, menu = 'Knowledge base actions') {
                await host.act(menu)
                await host.act(item)
            },
            said: words => host.text(words).waitFor(),
            focused: target => target.evaluate(async node => {
                for (let wait = 0; wait < 40 && node !== document.activeElement; wait++) await new Promise(done => setTimeout(done, 25))
                return node === document.activeElement
            }),
        }
        try {
            await exercise(tools)
            assert.deepEqual(host.errors, [])
        } catch (error) {
            await host.failed(error)
        }
    }
}

/** The tree, a page, its links, and the search. */
async function reading({ page, narrow, origin, library, open, go, row, link, press, act, menu, button, field, text, capture, focused, said }) {
    await open('/chats')
    if (narrow) {
        await act('Settings')
        await press(button(/^Knowledge/))
    } else {
        await openMore(page)
        await act('Knowledge')
    }
    // Shared bases come first, so one of them is open until the person chooses.
    await row('Sample welcome').waitFor()
    await page.waitForURL(origin + '/knowledge')
    await act('Knowledge base, Sample office handbook')
    await act('Sample scout, 1 not checked')
    await row('Sample index').waitFor()
    await page.waitForURL(origin + '/knowledge/' + library.own.id)
    assert.equal(await row(/not checked/).count(), 0, 'folders are closed at first')
    await button('Knowledge base, Sample scout, 1 not checked').waitFor()
    if (narrow) assert.equal(await go('Knowledge').getAttribute('aria-level'), '1')
    else await go('Sample index').waitFor()
    await capture('knowledge-tree')

    // The tree is one stop for Tab, and every key moves in it.
    await row('Sample index').focus()
    for (const [key, name] of [['ArrowDown', 'concepts, 2 pages'], ['ArrowRight', 'concepts, 2 pages'],
        ['ArrowRight', 'Office network, not checked'], ['ArrowDown', 'Router setup'], ['ArrowLeft', 'concepts, 2 pages'],
        ['End', 'sources, 1 page'], ['Home', 'Sample index'], ['r', 'Router setup'], ['o', 'Office network, not checked']]) {
        await page.keyboard.press(key)
        assert.ok(await focused(row(name)), key + ' goes to ' + name)
    }
    assert.equal(await page.locator('[role=treeitem][tabindex="0"]').count(), 1)
    await page.keyboard.press('Enter')
    await go('Office network').waitFor()
    await page.waitForURL(`${origin}/knowledge/${library.own.id}/${library.page('concepts/office-network').id}`)
    assert.equal(await focused(narrow ? go('Office network') : row('Office network, not checked')), true)
    await text('This page came from outside. Read it before a bot relies on it.').waitFor()
    await text(/^Changed by Sample scout, /).waitFor()
    assert.match(await page.title(), /^Office network /)
    await capture('knowledge-not-checked')

    // A link in a page opens the other page, and the way back is the browser's own.
    await link('Router setup').press('Enter')
    await go('Router setup').waitFor()
    await page.goBack()
    await go('Office network').waitFor()
    if (narrow) {
        await act('Pages')
        assert.ok(await focused(row('Office network, not checked')))
    }

    // What a page holds is drawn as text. Nothing runs, nothing is loaded, and only a page opens.
    await press(row('Sample index'))
    await go('Sample index').waitFor()
    await text(/<script>window\.sampleRan = true<\/script>/).waitFor()
    assert.equal(await page.evaluate(() => 'sampleRan' in window), false)
    assert.deepEqual(await page.getByRole('main').getByRole('link').evaluateAll(nodes => nodes.map(node => node.getAttribute('aria-label') ?? node.textContent)),
        ['the office network', 'the router', 'the backup plan, no page yet'])
    assert.equal(await page.locator('img[src*="example.com"]').count(), 0)
    await capture('knowledge-page')
    // The windows run side by side and share one clipboard, so each keeps its own copy.
    await page.evaluate(() => { navigator.clipboard.writeText = async words => { window.sampleCopy = words } })
    await act('Page actions')
    await capture('knowledge-page-menu')
    await act('Copy link')
    await said('Link copied.')
    assert.equal(await page.evaluate(() => window.sampleCopy), `${origin}/knowledge/${library.own.id}/${library.page('index').id}`)
    await act('Close this message')

    // The search takes the place of the tree and gives it back as it was.
    if (narrow) await act('Pages')
    await field('Search pages').fill('router butt')
    await said('1 page found.')
    await capture('knowledge-search')
    assert.ok(!page.url().includes('router'))
    await button('Router setup, concepts/router-setup').press('Enter')
    await go('Router setup').waitFor()
    if (narrow) await act('Pages')
    await field('Search pages').press('Escape')
    await row('Router setup').waitFor()
    assert.equal(await field('Search pages').inputValue(), '')
    await field('Search pages').fill('nothing like this')
    await said('No page matches these words.')
    await capture('knowledge-search-empty')
    await act('Clear the search')

    // A deep path and a long title stay inside the narrow window.
    for (const name of ['sources', 'surveys', '2026', 'autumn', 'north', 'ridge', 'volunteers', 'notes']) await press(row(name + ', 1 page'))
    await capture('knowledge-deep-tree')
    await press(row(/^Sample findings/))
    await go(/^Sample findings/).waitFor()
    await capture('knowledge-long-title')

    // The device keeps the base and the open folders.
    await open('/knowledge')
    await row('notes, 1 page').waitFor()

    await menu('Save a copy').then(() => said('Saved 4 pages.'))
    await act('Close this message')
}

const lost = 'This page has changed since you opened it.'

/** The form: what it refuses, what it never throws away, and what a save does. */
async function writing({ page, narrow, origin, library, given, writes, open, go, row, press, act, button, field, text, capture, focused, said, last }) {
    const network = library.page('concepts/office-network')
    const address = `/knowledge/${library.own.id}/${network.id}`
    await open(address)
    await go('Office network').waitFor()
    await act('Edit page')
    assert.ok(await focused(field('Title')))
    await text('Saving also marks the page as checked.').waitFor()
    await capture('knowledge-edit')

    // A refusal stands at the field it is about.
    await field('Title').fill('')
    await act('Save page')
    await text('Give the page a title.').waitFor()
    await field('Title').fill('Office network')
    await field('Path').fill('index')
    await act('Save page')
    await text('There is already a page at this path.').waitFor()
    await field('Path').fill('concepts/office-network')
    await field('Text').fill('a'.repeat(1700))
    await text('1,700 of 2,000 characters').waitFor()
    await field('Text').fill('a'.repeat(2100))
    await field('Text').press('Control+Enter')
    await text(/^A page may hold at most 2,000 characters, and this one has 2,100\./).waitFor()
    await field('Title').scrollIntoViewIfNeeded()
    await capture('knowledge-edit-refused')

    // Leaving with changes asks first, from the form and from the navigation.
    await field('Text').press('Escape', { delay: 80 })
    await text('Leave without saving?').waitFor()
    await capture('knowledge-edit-leave')
    await act('Keep editing')
    assert.equal((await field('Text').inputValue()).length, 2100)
    if (!narrow) {
        await row('Sample index').click()
        await act('Keep editing')
        assert.equal(new URL(page.url()).pathname, address)
    }

    // The link is written where the cursor is.
    await field('Text').fill('See . My own words.')
    const lineStart = process.platform === 'darwin' ? 'Meta+ArrowLeft' : 'Home'
    for (const key of [lineStart, ...Array(4).fill('ArrowRight')]) await field('Text').press(key)
    assert.deepEqual(await field('Text').evaluate(node => [node.selectionStart, node.selectionEnd]), [4, 4])
    await act('Add a link')
    await capture('knowledge-add-link')
    await page.getByRole('dialog').getByLabel('Search pages').fill('router')
    await act('Router setup, concepts/router-setup')
    assert.equal(await field('Text').inputValue(), 'See [Router setup](concepts/router-setup.md). My own words.')
    assert.ok(await focused(field('Text')))

    // Another person saved first. Both texts are there, and no word is lost.
    library.change('concepts/office-network', { text: 'What another person wrote.' })
    await act('Save page')
    await text(lost).waitFor()
    await act('Show the new page')
    await text('What another person wrote.').waitFor()
    await capture('knowledge-edit-conflict')
    await act('Save page')
    await text(lost).waitFor()
    assert.equal(library.page('concepts/office-network').text, 'What another person wrote.')
    await act('Keep my text')
    assert.equal(await text(lost).count(), 0)
    await act('Save page')
    await said('Page saved.')
    assert.ok(await focused(go('Office network')))
    assert.match(library.page('concepts/office-network').text, /My own words/)
    assert.equal(last().body.expectedUpdatedAt.length, 32)
    assert.equal(await text('Not checked').count(), 0)
    await capture('knowledge-saved')
    await act('Undo')
    await said('Change undone.')
    await text('What another person wrote.').waitFor()

    // The page was removed meanwhile, and the text makes it again.
    await act('Edit page')
    await field('Text').fill('Words that stay.')
    library.remove('concepts/office-network')
    await act('Save page')
    await text('This page was removed. Create it again to keep your text.').waitFor()
    await capture('knowledge-edit-removed')
    await act('Create page')
    await said('Page created.')
    assert.equal(library.page('concepts/office-network').text, 'Words that stay.')

    // A failed save keeps the words.
    await act('Edit page')
    await field('Text').fill('Kept through a failure.')
    given.serve = ({ method }) => method === 'PUT' ? [{}, 503] : undefined
    await act('Save page')
    await text('The server did not confirm the change. Try again.').waitFor()
    assert.equal(await field('Text').inputValue(), 'Kept through a failure.')
    given.serve = () => undefined
    await act('Cancel')
    await act('Discard changes')
    await text('Words that stay.').waitFor()

    // A page that is linked to and not written opens the form at its path.
    await open(`/knowledge/${library.own.id}/${library.page('index').id}`)
    const missing = page.getByRole('link', { name: 'the backup plan, no page yet' })
    await missing.press('Enter')
    assert.equal(await field('Path').inputValue(), 'concepts/backup-plan')
    await capture('knowledge-new-page')
    await field('Title').fill('Sample backup plan')
    await field('Text').fill('Copy the sample files every Friday.')
    const before = writes.length
    await field('Text').press('Control+Enter')
    await go('Sample backup plan').waitFor()
    assert.deepEqual(writes.slice(before).map(({ method, body }) => [method, body]), [['POST',
        { title: 'Sample backup plan', path: 'concepts/backup-plan', text: 'Copy the sample files every Friday.' }]])
    if (narrow) await act('Pages')
    await press(row('Sample backup plan'))
    await go('Sample backup plan').waitFor()
}

/** Approving, removing, and the history with its Undo. */
async function takingBack({ page, narrow, origin, library, given, open, go, row, act, menu, button, link, text, capture, focused, said, thread }) {
    const at = name => `/knowledge/${library.own.id}/${library.page(name).id}`
    await open(at('concepts/office-network'))
    await act('Approve page')
    await said('Page approved.')
    assert.ok(await focused(go('Office network')))
    assert.equal(library.page('concepts/office-network').tainted, false)
    await act('Undo')
    await said('Change undone.')
    await button('Approve page').waitFor()

    // Someone changed the page while it was read, so it is shown again before it is approved.
    library.change('concepts/office-network', { text: 'A newer sample text.' })
    await act('Approve page')
    await said(lost)
    await text('A newer sample text.').waitFor()

    await menu('Remove page', 'Page actions')
    await said('Page removed.')
    await page.waitForURL(origin + '/knowledge/' + library.own.id)
    assert.ok(await focused(row('Router setup')))
    await capture('knowledge-removed')
    await act('Undo')
    await said('Change undone.')
    await go('Office network').waitFor()
    await text('A newer sample text.').waitFor()

    // The history of the base. The lines of one change open to the page before and after it.
    if (narrow) await act('Pages')
    given.serve = ({ endpoint }) => endpoint.endsWith('/changes') ? [{}, 503] : undefined
    await menu('History')
    await text('DroverHand could not load the history. The server did not answer. Try again.').waitFor()
    given.serve = () => undefined
    await act('Try again')
    await button('You undid a change to Office network').first().waitFor()
    const changed = button('Another person changed Office network')
    await changed.press('Enter')
    await page.getByRole('group', { name: 'Before' }).waitFor()
    await page.getByRole('group', { name: 'After' }).getByText('A newer sample text.').waitFor()
    await capture('knowledge-history')
    await button('Undo: Another person changed Office network').press('Enter')
    await said('Change undone.')
    assert.match(library.page('concepts/office-network').text, /two routers/)
    await button('Undo').press('Enter')
    await text('A newer sample text.').first().waitFor()
    await act('Undo: Sample scout created Router setup')
    await button('You undid a change to Router setup').waitFor()
    assert.equal(library.page('concepts/router-setup'), undefined)
    await act('Undo: Sample scout created Router setup')
    await said('There is nothing to undo. The page is already as it was before.')
    await act('Close history')
    await button('Knowledge base actions').waitFor()

    // More than one answer holds: the earlier lines come when they are asked for, down to the first.
    library.fill(60)
    await menu('History')
    await act('Show earlier changes')
    await text('That is the start of the history.').waitFor()
    await button('Sample scout created Sample index').waitFor()
    await act('Close history')

    // One page's own lines, and the conversation a line came from.
    await open(at('concepts/office-network'))
    await menu('History of this page', 'Page actions')
    await text('History of Office network').waitFor()
    await button('Sample scout created Office network').waitFor()
    assert.equal(await button(/created Sample index/).count(), 0)
    await page.getByRole('dialog').getByRole('button', { name: 'Open the conversation' }).press('Enter')
    await page.waitForURL(origin + '/chats/' + thread.id)
}

/** A copy out, and pages in: an archive, a folder, and an import that changed since it was looked at. */
async function bringingIn({ page, narrow, library, given, writes, open, go, act, menu, button, text, capture, said }) {
    await open('/knowledge/' + library.own.id)
    const download = page.waitForEvent('download')
    await menu('Save a copy')
    assert.equal((await download).suggestedFilename(), 'Sample scout.zip')
    await said('Saved 4 pages.')

    await menu('Import pages')
    await text('Nothing is kept until you have looked at it.').waitFor()
    await capture('knowledge-import')
    const archive = async () => {
        const picking = page.waitForEvent('filechooser')
        await act('Choose archive')
        await (await picking).setFiles({ name: 'sample.zip', mimeType: 'application/zip', buffer: Buffer.from('sample archive') })
    }
    given.serve = ({ endpoint }) => endpoint.endsWith('/review') ? [{ title: 'There is no Markdown file in this import.' }, 409] : undefined
    await archive()
    await text('There is no Markdown file in this import.').waitFor()
    await capture('knowledge-import-refused')
    given.serve = () => undefined
    await archive()
    await button('Import 2 pages').waitFor()
    await act('Sample first week, guides/first-week, New')
    await text('The rest is not shown here.').waitFor()
    await text('1 other file is left out.').waitFor()
    await capture('knowledge-import-review')
    assert.equal(library.page('guides/first-week'), undefined, 'a review keeps nothing')
    const switched = page.getByRole('switch', { name: 'Replace 1 page that is here already' })
    if (narrow) await switched.tap()
    else await switched.press('Space')
    await button('Import 3 pages').waitFor()

    // The import is not the one that was looked at, so it is looked at again.
    given.serve = ({ endpoint }) => endpoint.endsWith('/import-file')
        ? [{ title: 'This import is not what you reviewed. Review it again.' }, 409] : undefined
    await act('Import 3 pages')
    await text('This import is not what you reviewed. Review it again.').waitFor()
    await capture('knowledge-import-changed')
    given.serve = () => undefined
    await act('Review again')
    await act('Import 2 pages')
    await said('Imported 2 pages. They are marked as not checked.')
    assert.deepEqual(writes.filter(row => row.endpoint.includes('/import-file')).map(row => String(row.body)), Array(5).fill('sample archive'))
    assert.ok(library.page('guides/first-week').tainted)
    assert.match(library.page('concepts/office-network').text, /two routers/)
    await act('Undo')
    await said('Change undone.')
    assert.equal(library.page('guides/first-week'), undefined)
    assert.equal(library.page('guides/second-week'), undefined)

    // A folder goes as its Markdown files. The others stay on the device.
    const folder = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-knowledge-'))
    try {
        await fs.mkdir(path.join(folder, 'notes'))
        await fs.writeFile(path.join(folder, 'notes', 'walk.md'), 'A sample walk.')
        await fs.writeFile(path.join(folder, 'photo.png'), 'not a page')
        await menu('Import pages')
        const picking = page.waitForEvent('filechooser')
        await act('Choose folder')
        await (await picking).setFiles(folder)
        await text('2 other files are left out.').waitFor()
        assert.deepEqual(writes.at(-1).body, { files: [{ path: 'notes/walk.md', text: 'A sample walk.' }] })
        await act('Import 1 page')
        await said('Imported 1 page. It is marked as not checked.')
        await menu('Import pages')
        const again = page.waitForEvent('filechooser')
        await act('Choose folder')
        await (await again).setFiles(folder)
        await text('Every page of this import is here already.').waitFor()
        assert.equal(await button(/^Import \d/).count(), 0)
        await capture('knowledge-import-nothing')
        await act('Close')
    } finally {
        await fs.rm(folder, { recursive: true, force: true })
    }
}

/** The links as a drawing and in words, by keyboard and by touch. */
async function links({ page, narrow, origin, library, given, open, go, act, menu, button, text, capture, focused, field }) {
    await open('/knowledge/' + library.own.id)
    const show = async () => narrow ? menu('Show links') : act('Show links')
    given.serve = ({ endpoint }) => endpoint.endsWith('/graph') ? [{}, 503] : undefined
    await show()
    await text('DroverHand could not load the links').waitFor()
    given.serve = () => undefined
    await act('Try again')
    const drawing = page.getByTestId('link-drawing')
    const dot = name => drawing.getByRole('button', { name })
    // The narrow window starts with the list. Both hold the same links.
    if (!narrow) await act('Show as a list')
    await text('Links to').first().waitFor()
    await button('concepts/backup-plan, no page yet').waitFor()
    await capture('knowledge-links-list')
    await act('Show as a drawing')
    await dot('Sample index, links to 3 pages, linked from 1 page').waitFor()
    await dot('concepts/backup-plan, no page yet').waitFor()
    await dot('Office network, links to 1 page, linked from 1 page').waitFor()
    await capture('knowledge-links')
    const place = async name => (await dot(name).boundingBox()).x
    const still = await place('Router setup, links to 1 page, linked from 2 pages')
    await act('Zoom in')
    assert.notEqual(await place('Router setup, links to 1 page, linked from 2 pages'), still)
    await act('Fit')
    assert.equal(await place('Router setup, links to 1 page, linked from 2 pages'), still)

    // The first press says what a page is linked to, and the second opens it.
    const router = dot('Router setup, links to 1 page, linked from 2 pages')
    await router.focus()
    await page.keyboard.press('Enter')
    await text('Linked from 2 pages').waitFor()
    assert.ok(await focused(router))
    await capture('knowledge-links-panel')
    await page.keyboard.press('Enter')
    await go('Router setup').waitFor()
    await page.waitForURL(`${origin}/knowledge/${library.own.id}/${library.page('concepts/router-setup').id}`)
    if (narrow) await act('Pages')
    await show()
    await dot(/^concepts\/backup-plan/).focus()
    await page.keyboard.press('Escape')
    await (narrow ? field('Search pages') : go('Router setup')).waitFor()
    assert.equal(await drawing.count(), 0)

    // A large base starts near one page.
    library.fill(320)
    await open('/knowledge/' + library.own.id)
    await show()
    await text('Showing the pages near Sample index.').waitFor()
    await capture('knowledge-links-large')
    await act('Show all 324 pages')
    await dot(/^Sample page 319,/).waitFor()

    // A base without links still shows its pages.
    await open('/knowledge/' + library.office.id)
    await show()
    await text('No page links to another yet.').waitFor()
    await dot('Sample welcome, links to 0 pages, linked from 0 pages').waitFor()
}

/** Shared bases: who may use one, its name, and removing it. A member has none of it. */
async function sharing({ page, space, bot, other, library, writes, open, go, act, menu, button, field, text, capture, said, last }) {
    await open('/knowledge/' + library.own.id)
    await act('Knowledge base, Sample scout, 1 not checked')
    await capture('knowledge-bases')
    await act('New shared knowledge base')
    assert.equal(await button('Create knowledge base').isDisabled(), true)
    await field('Name').fill('Sample office handbook')
    await act('Access of Sample scout, No access')
    await act('Can read and write')
    await act('Access of Sample archivist with a long name, No access')
    await act('Can read')
    await capture('knowledge-new-base')
    await act('Create knowledge base')
    await text('There is already a knowledge base with this name.').waitFor()
    await field('Name').fill('Sample trail guide')
    await act('Create knowledge base')
    await said('Knowledge base created.')
    assert.deepEqual(last().body, { name: 'Sample trail guide',
        bots: [{ botId: bot.id, canWrite: true }, { botId: other.id, canWrite: false }] })
    await text('Ask a bot in a conversation to keep something, or write the first page.').waitFor()
    await capture('knowledge-empty-base')

    await menu('Bots and name')
    await field('Name').fill('Sample guide')
    await act('Access of Sample archivist with a long name, Can read')
    await act('No access')
    await act('Save changes')
    await said('Changes saved.')
    await button('Knowledge base, Sample guide').waitFor()
    assert.deepEqual(last().body.bots, [{ botId: bot.id, canWrite: true }])

    await menu('Remove knowledge base')
    await text('0 pages and their history are removed. This cannot be undone. Save a copy first to keep them.').waitFor()
    await act('Keep it')
    await menu('Remove knowledge base')
    await capture('knowledge-remove-base')
    await act('Remove')
    await said('Removed Sample guide.')
    assert.equal(last().method, 'DELETE')
    assert.equal(library.bases.length, 2)

    // A bot's own base has no name of its own, and the bot itself always keeps it.
    await open('/knowledge/' + library.own.id)
    await menu('Bots and name')
    await text('Bots that use Sample scout’s pages').waitFor()
    assert.equal(await field('Name').count(), 0)
    assert.equal(await button(/^Access of Sample scout/).count(), 0)
    await text('Can read and write').waitFor()
    await act('Cancel')

    // A bot that has written nothing gets its base with the first page, not by being looked at.
    await act('Knowledge base, Sample scout, 1 not checked')
    await act('Sample archivist with a long name')
    await text('Ask Sample archivist with a long name in a conversation to keep something, or write the first page.').waitFor()
    assert.equal(library.bases.length, 2)
    await act('New page')
    await field('Title').fill('Sample first page')
    await field('Path').fill('first')
    await act('Create page')
    await go('Sample first page').waitFor()
    assert.deepEqual(writes.slice(-2).map(row => row.endpoint), [`/bots/${other.id}/knowledge`, `/knowledge/${library.bases[2].id}/pages`])

    space.role = 'member'
    await open('/knowledge/' + library.office.id)
    await act('Knowledge base actions')
    await button('Import pages').waitFor()
    assert.equal(await button('Bots and name').count() + await button('Remove knowledge base').count(), 0)
    await capture('knowledge-member')
    await page.keyboard.press('Escape')
    await act('Knowledge base, Sample office handbook')
    await button('Sample archivist with a long name').waitFor()
    assert.equal(await button('New shared knowledge base').count(), 0)
}

/** Loading, empty, failed and gone. */
async function states({ page, narrow, origin, library, given, open, go, row, press, act, button, text, capture }) {
    const held = Promise.withResolvers()
    given.serve = ({ endpoint }) => endpoint === '/knowledge' ? held.promise.then(() => library.answer({ endpoint, method: 'GET' })) : undefined
    await open('/knowledge/' + library.own.id)
    await text('Loading knowledge.').waitFor()
    await capture('knowledge-loading')
    given.serve = () => undefined
    held.resolve()
    await row('Sample index').waitFor()

    const slow = Promise.withResolvers()
    const index = library.page('index')
    given.serve = call => call.endpoint.endsWith(index.id) ? slow.promise.then(() => library.answer(call)) : undefined
    await open(`/knowledge/${library.own.id}/${index.id}`)
    await text('Loading the page.').waitFor()
    if (!narrow) await row('Sample index').waitFor()
    await capture('knowledge-loading-page')
    given.serve = () => undefined
    slow.resolve()
    await go('Sample index').waitFor()

    for (const [name, broken] of [['knowledge-failed', '/knowledge'], ['knowledge-failed-pages', '/pages'], ['knowledge-failed-page', index.id]]) {
        given.serve = ({ endpoint }) => endpoint.endsWith(broken) ? [{}, 503] : undefined
        await open(`/knowledge/${library.own.id}/${index.id}`)
        await text('DroverHand could not load the pages').waitFor()
        await text('The server did not answer. Try again.').waitFor()
        await capture(name)
        given.serve = () => undefined
        await act('Try again')
        await go('Sample index').waitFor()
    }

    await open(`/knowledge/${library.own.id}/${randomUUID()}`)
    await text('This page is not here').waitFor()
    await capture('knowledge-page-gone')
    await act('Show the history')
    await button('Sample scout created Sample index').waitFor()
    await act('Close history')

    await open('/knowledge/' + randomUUID())
    await text('This knowledge base is not here').waitFor()
    await capture('knowledge-base-gone')
    await act('Show all knowledge')
    await row(/^Sample (index|welcome)$/).waitFor()

    // A base without an index opens no page by itself.
    await open('/knowledge/' + library.office.id)
    await row('Sample welcome').waitFor()
    if (!narrow) await text('Choose a page.').waitFor()

    given.serve = ({ endpoint }) => endpoint === '/bots' ? [[]]
        : endpoint === '/knowledge' ? [{ bases: [], pages: 0, maxPages: null, maxPageCharacters: null }] : undefined
    await open('/knowledge')
    await text('No knowledge yet').waitFor()
    await capture('knowledge-none')
    await act('Create a bot')
    await page.waitForURL(origin + '/crew/new')
}

/** A link to a page in a reply, the card of a search, and what a bot filed. */
async function inConversation({ page, narrow, origin, library, given, messages, user, thread, open, go, act, button, link, text, capture, focused }) {
    const runs = [randomUUID(), randomUUID()], calls = Array.from({ length: 4 }, () => randomUUID())
    const router = library.page('concepts/router-setup'), address = `/knowledge/${library.own.id}/${router.id}`
    const place = { path: router.path, title: router.title, link: address }
    const wrote = library.change('concepts/router-setup', { text: 'What the sample bot filed.' }, { botId: thread.botId, threadId: thread.id })
    const message = (role, parts, run, at) => ({
        id: randomUUID(), threadId: thread.id, role, parts, runId: run, position: messages.length + 1, runPrincipalUserId: user.userId,
        createdAt: `2026-12-22T1${at}:00:00Z`, ...(role === 'user' && { authorUserId: user.userId }),
    })
    const words = value => [{ kind: 'text', text: value }]
    const called = (tool, at, given) => ({ kind: 'tool_call', toolName: tool, toolCallId: calls[at], arguments: JSON.stringify(given) })
    const answered = (at, value) => ({ kind: 'tool_result', toolCallId: calls[at], result: JSON.stringify(value), isError: false })
    messages.push(message('user', words('We keep the sample logo on the left of the invoice.'), randomUUID(), 0))
    const found = [
        { text: messages[0].parts[0].text, at: '2026-12-03T10:00:00+00:00', from: 'conversation', said_by: 'person', conversation: null, thread_id: thread.id, message_id: messages[0].id },
        { text: 'Sample invoices go out on Fridays.', at: '2026-11-12T10:00:00+00:00', from: 'notes' },
    ]
    messages.push(
        message('user', words('What did we decide about the invoice layout?'), runs[0], 1),
        message('assistant', [called('memory_search', 0, { query: 'the invoice layout' }), called('memory_search', 1, { query: 'the letterhead' })], runs[0], 1),
        message('tool', [answered(0, { query: 'the invoice layout', results: found }), answered(1, { query: 'the letterhead', results: [] })], runs[0], 1),
        message('assistant', words(`The logo stays on the left. The router is described in [Router setup](${address}), and [this](https://example.com/knowledge.md) is elsewhere.`), runs[0], 1),
        message('user', words('Keep what I said about the router.'), runs[1], 2),
        message('assistant', [called('knowledge_search', 2, { query: 'router' }), called('knowledge_write', 3, { path: router.path })], runs[1], 2),
        message('tool', [answered(2, { query: 'router', results: [place] }), answered(3, { ...place, saved: 'changed', change_id: wrote.changeId })], runs[1], 2),
        message('assistant', words('I wrote it down.'), runs[1], 2),
    )
    await open('/chats/' + thread.id)
    const search = button('Searched past conversations for "the invoice layout"')
    await search.waitFor()
    assert.equal(await text('Sample invoices go out on Fridays.').count(), 0, 'closed at first')
    await search.press('Enter')
    await text('December 3, 2026').waitFor()
    await text('Note, November 12, 2026').waitFor()
    await act('Searched past conversations for "the letterhead"')
    await text('Nothing found.').waitFor()
    await search.scrollIntoViewIfNeeded()
    await capture('memory-search-card')
    assert.equal(await button(/^Open in conversation/).count(), 1, 'a note has no conversation to open')
    await act('Open in conversation: We keep the sample logo on the left of the invoice.')
    await page.getByTestId('chat-history').getByText('We keep the sample logo on the left of the invoice.', { exact: true }).first().waitFor()

    await act('Found 1 page for "router"')
    await button('Router setup').waitFor()
    await act('Undo: Changed Router setup')
    await text('Undone').waitFor()
    await text('Undone').scrollIntoViewIfNeeded()
    await capture('knowledge-in-conversation')
    assert.match(library.page('concepts/router-setup').text, /ten sample seconds/)

    // The link opens the page without another page load, and the other address stays text.
    assert.equal(await page.getByTestId('chat-history').getByRole('link').count(), 1)
    await page.evaluate(() => { window.sampleStays = true })
    await link('Router setup').press('Enter')
    await go('Router setup').waitFor()
    await page.waitForURL(origin + address)
    assert.equal(await page.evaluate(() => window.sampleStays), true)
    assert.ok(await focused(go('Router setup')))

    // The source of a page leads back to the conversation it came from.
    await open(`/knowledge/${library.own.id}/${library.page('concepts/office-network').id}`)
    await act('Open the conversation')
    await page.waitForURL(origin + '/chats/' + thread.id)
}

/** What a person sees of search by meaning: the bot editor, Status, and the setting of a model. */
async function settings({ page, narrow, origin, bot, library, given, open, press, act, button, field, text, capture, last, writes }) {
    let index = { state: 'no_model', sentence: 'Search by meaning is off: no model connection offers embeddings.', waiting: 0, connectionId: null, model: null }
    let saved = { ...bot, memorySettings: { ...bot.memorySettings, enabled: true, maxSearchResults: null, maxSearchCharacters: null } }
    let status = index.sentence, guide
    // Both kinds that make embeddings have the tick.
    const connection = { id: bot.modelConnectionId, kind: narrow ? 'openai' : 'openai_compatible', name: 'Sample connection', status: 'ready', hasKey: true }
    const entry = {
        model: 'sample-embedder', displayName: 'Sample embedder', state: 'available', lastSeenAt: '2026-12-19T12:00:00Z',
        capabilities: {
            contextSize: 8192, maxOutputSize: null, streaming: true, toolCalling: false, vision: false, reasoning: false, reasoningEfforts: [],
            structuredOutput: false, webSearch: false, imageGeneration: false, embeddings: false, speechToText: false, textToSpeech: false, realtimeVoice: false,
        },
        price: { inputPerMillion: null, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD' },
        traits: [], privacyMode: null, operatorSet: [],
    }
    const project = { id: randomUUID(), name: 'Sample field survey', description: 'Survey notes', instructions: '', botIds: [bot.id], knowledgeBaseId: null }
    given.serve = ({ endpoint, method, body }) => {
        if (endpoint === '/memory-search') return [index]
        if (endpoint === `/bots/${bot.id}/definition`) {
            if (method === 'PUT') saved = { ...saved, memorySettings: { ...saved.memorySettings, ...body.memorySettings } }
            return [saved]
        }
        if (endpoint === '/status') return [{ serverRowsShown: true, rows: [
            { area: 'server', name: 'Database', state: 'ok', summary: 'Row isolation enforced.', checkedAt: null },
            { area: 'server', name: 'Search by meaning', state: guide ? 'off' : 'ok', summary: status, checkedAt: null, ...(guide && { guide }) },
        ] }]
        if (endpoint === '/model-connections') return [[connection]]
        if (endpoint === '/models') return [{ models: [{ connectionId: connection.id, name: entry.displayName, model: entry.model, favorite: false, provider: connection.name, kindName: 'Sample' }], unavailable: [] }]
        if (endpoint === `/model-connections/${connection.id}/models`) return [[entry]]
        if (endpoint.endsWith('/model-settings')) {
            entry.capabilities.embeddings = body.capabilities?.embeddings === true
            entry.operatorSet = entry.capabilities.embeddings ? ['embeddings'] : []
            return [entry]
        }
        if (endpoint === '/projects') return [[project]]
        if (endpoint === '/projects/' + project.id) {
            if (method === 'PUT') project.knowledgeBaseId = body.knowledgeBaseId
            return [project]
        }
    }
    const memory = async () => {
        await open('/crew/' + bot.id)
        await press(button(/^Memory and initiative/))
        await text(index.sentence).waitFor()
        await text(index.sentence).scrollIntoViewIfNeeded()
    }
    await memory()
    await text('To let this bot search past conversations, add a model connection that offers embeddings.').waitFor()
    await capture('memory-no-model')
    await act('Open model connections')
    await page.waitForURL(origin + '/connections')

    // The tick says where the text goes before a person saves it.
    await press(button(connection.name))
    await press(button(/^Sample embedder, /))
    await act('Edit capabilities')
    const tick = page.getByRole('switch', { name: 'Makes embeddings' })
    await tick.scrollIntoViewIfNeeded()
    await text('Turns on search by meaning. The text of this space’s messages, notes and knowledge pages is sent to this connection.').scrollIntoViewIfNeeded()
    await capture('makes-embeddings')
    if (narrow) await tick.tap()
    else await tick.press('Space')
    await act('Save changes')
    await text('Changes saved.').waitFor()
    assert.equal(last().body.capabilities.embeddings, true)
    await act('Reset overrides')
    await text(/This model stops making embeddings\.$/).waitFor()
    await act('Cancel')

    index = { ...index, state: 'waiting', sentence: 'Search index: 240 messages waiting.', waiting: 240 }
    await memory()
    assert.equal(await button('Open model connections').count(), 0)
    await field('Passages in one search').fill('5')
    await field('Characters in one search').fill('0')
    await text('Enter a search limit of 1 or more, or clear the field.').waitFor()
    await field('Characters in one search').fill('4000')
    await capture('memory-search-limits')
    await act('Save')
    await page.waitForFunction(() => !document.querySelector('[aria-label="Saving…"]'))
    assert.equal(last().body.memorySettings.maxSearchResults, 5)
    assert.equal(last().body.memorySettings.maxSearchCharacters, 4000)
    index = { ...index, state: 'turned_off', sentence: 'Search by meaning is turned off on this server.', waiting: 0 }
    await memory()
    await capture('memory-turned-off')
    await press(button(/^Knowledge/).last())
    await page.waitForURL(/\/knowledge/)
    await button('Knowledge base, Sample scout, 1 not checked').waitFor()

    // Status has three sentences. Only the missing extension has something to read.
    for (const [name, sentence, link] of [['up-to-date', 'Search index: up to date.'], ['waiting', 'Search index: 240 messages waiting.'],
        ['no-extension', 'Search by meaning is off: this database does not have the vector extension.', 'search-by-meaning']]) {
        status = sentence
        guide = link
        await open('/settings/status')
        await text(sentence).waitFor()
        await text(sentence).scrollIntoViewIfNeeded()
        assert.equal(await button('Open the guide: Search by meaning').count(), link ? 1 : 0)
        await capture('status-' + name)
    }
    const opened = page.context().waitForEvent('page')
    await act('Open the guide: Search by meaning')
    const guided = await opened
    assert.match(guided.url(), /self-hosting\.md#search-by-meaning$|^about:blank$/)
    await guided.close()

    // A project names the base its bots see first, and says so when none of them may read it.
    await open('/projects/' + project.id)
    if (!await button('Edit project').isVisible()) await act('Details')
    await text('Knowledge base').waitFor()
    await act('Edit project')
    await act('Knowledge base, None')
    await act('Sample office handbook')
    await text('No bot of this project can read it. Choose its bots in Knowledge.').waitFor()
    await text('No bot of this project can read it. Choose its bots in Knowledge.').scrollIntoViewIfNeeded()
    await capture('project-knowledge-choice')
    await act('Save')
    await button('Edit project').waitFor()
    assert.equal(last().body.knowledgeBaseId, library.office.id)
    await capture('project-knowledge')
    await act('Sample office handbook')
    await page.waitForURL(origin + '/knowledge/' + library.office.id)
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkKnowledge(browser, process.env.DROVER_BROWSER_BUILD)
        console.log('Knowledge passed at 360 and 1280 px, dark and light.')
    } finally {
        await browser.close()
    }
}
