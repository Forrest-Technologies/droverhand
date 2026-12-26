// What a person's bots remember: notes for every bot, what fits, bringing notes in, the memory service, the context
// ring, the summary and the model picker. Run after npm run browser, or pass the shared proof's build.
// Set DROVER_MEMORY_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { within } from './findHost.mjs'
import { memoryHost, shots } from './memoryHost.mjs'
import { checkMemoryModels } from './memoryModels.mjs'
import { checkModelPicker } from './modelPicker.mjs'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { everySize } from './skillHost.mjs'

const noteLimit = 120

export async function checkMemory(browser, out) {
    await within(240, 'The memory check', async () => {
        if (shots) await fs.mkdir(shots, { recursive: true })
        await everySize(browser, rail, out)
        await everySize(browser, bringIn, out)
        await everySize(browser, privacy, out)
        await everySize(browser, settings, out)
        await everySize(browser, meter, out)
        await checkModelPicker(browser, out)
        await checkMemoryModels(browser, out)
    })
}

const note = (text, at, more) => ({
    id: randomUUID(), text, writtenBy: 'person', changedAt: `2026-12-${String(22 - at).padStart(2, '0')}T12:00:00.123456Z`, origin: null, ...more,
})
const tool = (name, grant) => ({
    toolId: randomUUID(), title: name, name, grant, description: '', ceiling: 'allow', source: 'builtin', sensitivity: 'low',
    state: 'ready',
})

/** Answers as the server does for the notes for every bot, the notes of one bot, and notes brought in from a text. */
function memory(botId, notes) {
    const state = { about: [], notes, limit: 1000, allowance: 2000, fits: 14, tools: 'allow', failing: 0, clash: false, leads: false }
    const sum = rows => rows.reduce((total, row) => total + row.text.length, 0)
    state.answer = ({ endpoint, method, body, query }) => {
        if (endpoint === '/me/memory') {
            if (state.failing && state.failing--) return [{ title: 'The notes could not be read just now.' }, 503]
            return [{ notes: state.about, used: sum(state.about), limit: state.limit }]
        }
        if (endpoint === '/me/memory/notes') {
            if (body.text.length > noteLimit) return [{ title: tooLong(body.text) }, 400]
            state.about.unshift(note(body.text, 0))
            return [state.about[0], 201]
        }
        if (endpoint.startsWith('/me/memory/notes/')) {
            const at = state.about.findIndex(row => row.id === endpoint.split('/').at(-1))
            if (method === 'DELETE') {
                state.about.splice(at, 1)
                return [null, 204]
            }
            if (state.clash) {
                state.clash = false
                state.about[at] = { ...state.about[at], text: 'Prefers letters to calls.', changedAt: '2026-12-22T18:00:00.654321Z' }
                return [{ title: 'This note has changed since.' }, 409]
            }
            assert.equal(body.expectedUpdatedAt, state.about[at].changedAt, 'the time goes back as it came')
            state.about[at] = { ...state.about[at], text: body.text }
            return [state.about[at]]
        }
        if (endpoint === '/me/memory/import/propose') {
            assert.ok(['shared', botId].includes(query.get('target')))
            // A list item stays whole. Any other line is cut at what one note may hold, as the server does.
            const rows = String(body).split('\n').flatMap(line => /^[-*]\s/.test(line) ? [line.slice(1).trim()]
                : line.replace(/^#+.*/, '').match(new RegExp(`.{1,${noteLimit}}`, 'g')) ?? [])
            return [{ candidates: rows.map(text => ({ text, fits: text.length <= noteLimit })), maxNoteCharacters: noteLimit }]
        }
        if (endpoint === '/me/memory/import/save') {
            const kept = body.target === 'shared' ? state.about : state.notes
            const saved = [], refused = []
            for (const text of body.texts) {
                if (text.includes('quarter')) refused.push({ text, reason: 'Your notes for every bot are full. Shorten or remove one first.' })
                else saved.push(note(text, 0))
            }
            kept.unshift(...saved)
            return [{ saved, refused }]
        }
        const root = `/bots/${botId}/memory`
        if (endpoint === root) {
            const given = state.notes.map((row, at) => ({ ...row, given: at < state.fits }))
            return [{ enabled: true, nearlyFull: false, notes: given, allowanceCharacters: state.allowance,
                givenCharacters: sum(given.filter(row => row.given)), keptPrivate: state.kept }]
        }
        if (endpoint === root + '/private') {
            if (state.leads) return [{ title: 'This is your lead bot. Make another bot your lead first.' }, 409]
            state.kept = body.private
            return [null, 204]
        }
        if (endpoint === root + '/notes/restore') {
            state.notes.splice(state.gone.at, 0, state.gone.note)
            return [state.gone.note]
        }
        if (endpoint === root + '/notes') {
            state.notes.unshift(note(body.text, 0))
            return [state.notes[0], 201]
        }
        if (endpoint.startsWith(root + '/notes/')) {
            const [id, part] = endpoint.slice(root.length + 7).split('/')
            const at = state.notes.findIndex(row => row.id === id)
            if (part === 'forget') {
                state.gone = { at, note: state.notes.splice(at, 1)[0] }
                return [{ id, undo: 'sample-undo', undoUntil: '2100-01-01T00:00:00Z' }]
            }
            state.notes[at] = { ...state.notes[at], text: body.text }
            return [state.notes[at]]
        }
        if (endpoint === `/bots/${botId}/tools`)
            return [['memory.save', 'memory.list'].map(name => tool(name, state.tools))]
    }
    return state
}
const tooLong = text =>
    `A note may hold at most ${noteLimit} characters, and this one has ${text.length}. Keep one fact to a note, in fewer words.`

const trails = ['North ridge', 'Fern hollow', 'Lake loop', 'Old quarry', 'Pine shelf']
function twenty(count = 20) {
    return Array.from({ length: count }, (_, at) => note(
        at % 4 === 3 ? `Check the ${trails[at % 5]} gate before sunrise, report ${at + 1}.` : `${trails[at % 5]} was clear on visit ${at + 1}.`,
        at, at % 2 ? { writtenBy: 'bot' } : undefined))
}

/** Waits until a control can be used again after the request it was held for. */
async function settled(control) {
    await control.click({ trial: true })
}

async function rail(page, size) {
    let store
    const loading = Promise.withResolvers()
    let held = true
    const host = await memoryHost(page, size, async call => {
        if (call.endpoint === '/me/memory' && held) {
            await loading.promise
            held = false
        }
        return store.answer(call)
    })
    const { origin, bot, errors, narrow, button, text, field, act, key, focused, capture, last } = host
    store = memory(bot.id, twenty(19))
    store.failing = 1
    try {
        // Notes for every bot: loading, failed, empty, and the first one.
        await page.goto(`${origin}/talk/${bot.id}/memory`)
        await text('Loading your notes.').waitFor()
        await text('Every bot of yours in this space is given these.').waitFor()
        await capture('about-loading')
        loading.resolve()
        await button('Try again').waitFor()
        await capture('about-failed')
        await key('Try again')
        await text('No notes about you yet').waitFor()
        await capture('about-empty')
        await act('Add a note')
        assert.ok(await focused(field('Note about you')))
        await field('Note about you').fill('Lives near the coast and is up before six.')
        await act('Save note')
        await field('Note about you').waitFor({ state: 'detached' })
        await text('Lives near the coast and is up before six.').waitFor()
        assert.equal(last().endpoint, '/me/memory/notes')
        await key('Add a note about you')
        await field('Note about you').fill('x'.repeat(noteLimit + 5))
        await act('Save note')
        await page.getByRole('alert').getByText(/at most 120 characters/).waitFor()
        await field('Note about you').fill('Prefers short answers.')
        await act('Save note')
        await field('Note about you').waitFor({ state: 'detached' })
        await text('Prefers short answers.').waitFor()

        // An edit that crossed another one shows what the note says now and keeps the words.
        store.clash = true
        await button('Edit note about you').first().click()
        await field('Note about you').fill('Prefers short answers in the morning.')
        await act('Save note')
        await page.getByText('This note has changed since.').waitFor()
        await text('Prefers letters to calls.').waitFor()
        assert.equal(await field('Note about you').inputValue(), 'Prefers short answers in the morning.')
        await capture('about-changed-since')
        await act('Save note')
        await field('Note about you').waitFor({ state: 'detached' })
        await text('Prefers short answers in the morning.').waitFor()
        await settled(button('Edit note about you').first())
        assert.ok(await focused(button('Edit note about you').first()), 'the focus is back on the button that opened it')

        // A removed note comes back with the same words.
        await button('Remove note about you').first().press('Enter')
        await text('Note removed').waitFor()
        await text('Prefers short answers in the morning.').waitFor({ state: 'detached' })
        await settled(button('Undo removal'))
        assert.ok(await focused(button('Undo removal')))
        await capture('about-removed')
        await key('Undo removal')
        await text('Prefers short answers in the morning.').waitFor()
        assert.deepEqual(last(), { method: 'POST', endpoint: '/me/memory/notes', body: { text: 'Prefers short answers in the morning.' } })

        // What fits in this bot's memory, and what is left out.
        await text(`${bot.name} is given 14 of 19 notes on each run. The 5 oldest do not fit.`).waitFor()
        await capture('left-out')
        const list = page.getByText('Not given', { exact: true })
        await field('Search these notes').fill('visit 19')
        await text('1 of 19 notes').first().waitFor()
        assert.equal(await list.count(), 1)
        await capture('left-out-note')

        // The search narrows, says how many, and clears by keyboard and by button.
        await field('Search these notes').fill('')
        const asked = []
        const listen = request => asked.push(new URL(request.url()).pathname)
        page.on('request', listen)
        await field('Search these notes').pressSequentially('gate SUNRISE')
        await text('4 of 19 notes').first().waitFor()
        page.off('request', listen)
        assert.deepEqual(asked, [], 'typing asks the server for nothing')
        await capture('search-filtered')
        await field('Search these notes').press('Escape')
        assert.equal(await field('Search these notes').inputValue(), '')
        await field('Search these notes').fill('ridge bicycle')
        await text('No note says “ridge bicycle”.').waitFor()
        await capture('search-nothing')
        await key('Show all notes')
        assert.ok(await focused(field('Search these notes')))
        await field('Search these notes').fill('hollow gate')
        await text('1 of 19 notes').first().waitFor()
        await act('Add note')
        await field('Memory note').fill('Bring a lamp.')
        await act('Save note')
        await field('Memory note').waitFor({ state: 'detached' })
        await text('Bring a lamp.').waitFor()
        assert.equal(await field('Search these notes').inputValue(), 'hollow gate', 'a new note stays in view beside the search')
        await field('Search these notes').fill('')
        const saving = page.waitForEvent('download')
        await act(`Save ${bot.name}’s notes`)
        const file = await saving
        assert.match(file.suggestedFilename(), /^samplescout-notes-\d{4}-\d{2}-\d{2}\.md$/)
        const words = await fs.readFile(await file.path(), 'utf8')
        assert.equal(words.match(/^- /gm)?.length, 20, 'every note is in the file, whatever the search shows')
        await text('Notes saved.').waitFor()
        if (narrow) {
            const [title, save] = await Promise.all([text(`Your notes with ${bot.name}`).boundingBox(),
                button(`Save ${bot.name}’s notes`).boundingBox()])
            assert.ok(save.y < title.y + title.height && title.y < save.y + save.height, 'the title and Save are on one line')
        }

        // With every memory tool off the bot gets none of them, so the screen does not say it does.
        store.tools = 'off'
        await page.reload()
        await text(`Every memory tool is off for ${bot.name}, so it is given no notes.`).waitFor()
        assert.equal(await page.getByText(/is given \d+ of/).count(), 0)
        assert.equal(await list.count(), 0)
        await capture('tools-off')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

const pasted = [
    '# About me', '- Lives in a town by the sea.', '- Has two dogs.', '- Works on trail maps.', '- Reads the news at noon.',
    '- Closes the books each quarter.',
    '- Keeps a long list of every trail, gate and shelter between the coast and the ridge, with the state of each one and who to call.',
].join('\n')

async function bringIn(page, size) {
    let store
    const host = await memoryHost(page, size, call => store.answer(call))
    const { origin, bot, errors, narrow, button, text, field, act, key, focused, capture, last, writes } = host
    store = memory(bot.id, twenty(3))
    const tick = name => page.getByRole('checkbox', { name, exact: true })
    try {
        await page.goto(`${origin}/talk/${bot.id}/memory`)
        await act('More for your notes with ' + bot.name)
        await button('Bring notes in').waitFor()
        await capture('more-menu')
        await act('Bring notes in')
        await page.getByRole('dialog', { name: 'Bring notes in' }).waitFor()
        await capture('import-text')
        assert.ok(await button('Review notes').isDisabled())

        // Whose notes these become can change before they are read.
        await act('Keep them, For ' + bot.name)
        await capture('import-target')
        await act('For every bot')
        await field('Text to bring in').fill('# Only a heading')
        await act('Review notes')
        await text('Nothing in this text can be kept as a note.').waitFor()
        await capture('import-nothing')
        await act('Back to the text')
        assert.equal(await field('Text to bring in').inputValue(), '# Only a heading')

        // A file goes the same way. Nothing is ticked until a person ticks it.
        const choosing = page.waitForEvent('filechooser')
        await act('Choose a file')
        await (await choosing).setFiles({ name: 'about.md', mimeType: 'text/markdown', buffer: Buffer.from(pasted) })
        await text('0 chosen, 0 of 1,000 characters').last().waitFor()
        assert.equal(await page.getByRole('checkbox', { checked: true }).count(), 0)
        assert.ok(await button('Save notes').isDisabled())
        const long = pasted.split('\n').at(-1).slice(2)
        await text(`Too long by ${long.length - noteLimit} characters.`).waitFor()
        assert.ok(await tick(long).isDisabled())
        await capture('import-review')
        await tick('Has two dogs.').press('Space')
        await text('1 chosen, 13 of 1,000 characters').last().waitFor()
        await act('Select all')
        await page.getByText(/^5 chosen, /).last().waitFor()
        await act('Clear')
        await text('0 chosen, 0 of 1,000 characters').last().waitFor()

        // A line can be changed in place, and one that was too long can then be ticked.
        await act('Change ' + long)
        assert.ok(await focused(field('Note')))
        await capture('import-edit')
        await field('Note').fill('Keeps a list of every trail and shelter.')
        await act('Done')
        assert.ok(await tick('Keeps a list of every trail and shelter.').isEnabled())
        await act('Select all')
        await page.getByText(/^6 chosen, /).last().waitFor()
        await capture('import-chosen')
        if (narrow) {
            const [line, save] = await Promise.all([page.getByText(/^6 chosen, /).last().boundingBox(), button('Save notes').boundingBox()])
            assert.ok(line.y > 640 && save.y > 640 && save.y + save.height <= 800, 'the line and Save stay at the bottom')
        }

        // What the server refuses stays, with its reason.
        await key('Save notes')
        await text('5 saved. 1 did not fit.').last().waitFor()
        await text('Your notes for every bot are full. Shorten or remove one first.').waitFor()
        assert.equal(last().body.target, 'shared')
        assert.equal(last().body.texts.length, 6)
        await capture('import-refused')
        await act('Back to the text')
        await act('Close')
        await act('Discard draft')
        await text('5 saved. 1 did not fit.').last().waitFor()
        await text('Has two dogs.').waitFor()
        assert.ok(writes.filter(({ endpoint }) => endpoint.includes('propose')).every(({ endpoint }) => !endpoint.includes('dogs')),
            'no words of a note are in an address')

        // The same notes from Settings, for a person who is not in a conversation.
        await page.goto(origin + '/settings/about-you')
        await text('Has two dogs.').waitFor()
        await button('Bring notes in').waitFor()
        await capture('settings-about-you')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function privacy(page, size) {
    let store
    const host = await memoryHost(page, size, call => store.answer(call))
    const { origin, bot, errors, narrow, button, text, act, focused, capture, last, writes } = host
    store = memory(bot.id, twenty(3))
    const label = 'Keep these chats private'
    const choice = name => page.getByRole('switch', { name, exact: true })
    const flip = name => narrow ? choice(name).tap() : choice(name).click()
    try {
        // A server from before this choice says nothing about it, so nothing is offered.
        await page.goto(`${origin}/talk/${bot.id}/memory`)
        await text(`Your notes with ${bot.name}`).waitFor()
        await button('Add note').waitFor()
        assert.equal(await choice(label).count(), 0)

        store.kept = false
        await page.reload()
        await text('Your bots share what’s open in your chats, like promises and dates.').waitFor()
        await capture('private-off')

        // Turning it on asks first, and leaving changes nothing.
        await flip(label)
        const dialog = page.getByRole('dialog', { name: `Keep your chats with ${bot.name} private?` })
        await dialog.waitFor()
        await act('Cancel')
        await dialog.waitFor({ state: 'detached' })
        assert.equal(writes.length, 0)
        assert.ok(await focused(choice(label)), 'the focus is back on the switch')

        await choice(label).press('Space')
        await dialog.waitFor()
        await choice(`Remove what ${bot.name} already shared`).press('Space')
        await capture('private-ask')
        await button('Keep private').press('Enter')
        await text(`Your other bots don’t see what’s open in your chats with ${bot.name}.`).waitFor()
        assert.deepEqual(last(), { method: 'PUT', endpoint: `/bots/${bot.id}/memory/private`, body: { private: true, removeShared: true } })
        assert.ok(await choice(label).isChecked())
        await capture('private-on')

        // Turning it off takes one press.
        await flip(label)
        await text('Your bots share what’s open in your chats, like promises and dates.').waitFor()
        assert.deepEqual(last().body, { private: false, removeShared: false })

        // The lead works for every bot, so the server refuses, and the switch stays off.
        store.leads = true
        await flip(label)
        await act('Keep private')
        await page.getByRole('alert').getByText('This is your lead bot. Make another bot your lead first.').waitFor()
        await dialog.waitFor({ state: 'detached' })
        assert.ok(!await choice(label).isChecked())
        assert.deepEqual(last().body, { private: true, removeShared: false })
        await capture('private-lead')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function settings(page, size) {
    let store
    let saved
    let service = { name: 'Sample recall', working: true }
    const host = await memoryHost(page, size, call => {
        const { endpoint, method, body } = call
        if (endpoint === `/bots/${bot.id}/definition`) {
// What an edit leaves empty stays as it is.
            if (method === 'PUT') saved = { ...saved, ...Object.fromEntries(Object.entries(body).filter(([, value]) => value !== null)),
                memorySettings: { ...saved.memorySettings, ...body.memorySettings } }
            return [{ ...saved, memoryService: service }]
        }
        if (endpoint === '/memory-search')
            return [{ state: 'up_to_date', sentence: 'Search index: up to date.', waiting: 0, connectionId: null, model: null }]
        return store.answer(call)
    })
    const { origin, bot, errors, narrow, button, text, act, capture, last } = host
    store = memory(bot.id, twenty(3))
    saved = { ...bot, memorySettings: { ...bot.memorySettings, enabled: true, useMemoryService: true } }
    const toggle = page.getByRole('switch', { name: 'Learn from conversations with Sample recall', exact: true })
    const open = async () => {
        await page.goto(`${origin}/crew/${bot.id}`)
        await button(/^Memory and initiative/).click()
    }
    try {
        await open()
        await toggle.waitFor()
        await text('Your messages and this bot’s replies in private conversations are sent to Sample recall. Deleting a conversation removes it there too.').waitFor()
        assert.equal(await page.getByText(/isn’t answering/).count(), 0)
        await toggle.scrollIntoViewIfNeeded()
        await capture('service-working')
        await toggle.press('Space')
        await act('Save')
        await page.waitForFunction(() => !document.querySelector('[aria-label="Saving…"]'))
        assert.equal(last().method, 'PUT')
        assert.equal(last().body.memorySettings.useMemoryService, false)

        service = { name: 'Sample recall', working: false }
        saved.memorySettings.useMemoryService = true
        await open()
        await text('Sample recall isn’t answering right now. This bot still works and still keeps its own notes.').waitFor()
        await toggle.scrollIntoViewIfNeeded()
        await capture('service-silent')
        service = { name: 'Sample recall', working: true, waiting: true, leadRecalls: true }
        await open()
        await text('Sample recall is waiting for models, so it isn’t learning yet. The server owner chooses them in Settings.').waitFor()
        await page.getByText(/Your lead bot can recall it too, unless you keep these chats private\./).waitFor()
        await toggle.scrollIntoViewIfNeeded()
        await capture('service-waiting')
        service = null
        await open()
        await page.getByText(/note/i).first().waitFor()
        assert.equal(await toggle.count(), 0, 'a server without a service shows no switch')
        assert.ok(narrow || errors.length === 0)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function meter(page, size) {
    let store
    let more = true
    let refuse = ''
    let ring = { contextSize: 64000, percent: 22 }
    let summaries = 0
    let summary = { text: null, messagesCovered: 0, updatedAt: null, serverWrites: true }
    const parts = { spaceInstructions: 400, instructions: 900, outputStyle: 60, tools: 3200, notesAndSkills: 740, summary: 1100, messages: 7800 }
    const host = await memoryHost(page, size, call => {
        const root = '/threads/' + thread.id
        if (call.endpoint === root + '/context') return [{ tokens: 14200, ring,
            parts: Object.entries(parts).map(([part, tokens]) => ({ part, tokens })) }]
        if (call.endpoint === root + '/context/shorten') return refuse ? [{ title: refuse }, 409] : [{ more }]
        if (call.endpoint === root + '/summary') {
            summaries++
            return [summary]
        }
        return store.answer(call)
    })
    const { origin, bot, thread, errors, button, text, act, key, capture } = host
    store = memory(bot.id, twenty(3))
    try {
        await page.goto(`${origin}/chats/${thread.id}`)
        const circle = button('Context 22% full')
        await circle.waitFor()
        assert.equal(await page.getByText('22%').count(), 0, 'the ring shows no number')
        await capture('ring')
        await key('Context 22% full')
        await text('14,200 of 64,000 tokens').waitFor()
        for (const name of ['Space instructions for every bot', 'Instructions', 'Your reply style', 'Tools', 'Notes and skills',
            'Running summary', 'Recent messages']) await text(name).waitFor()
        const shown = await page.getByLabel(/ tokens, /).evaluateAll(rows => rows.map(row =>
            Number(/, ([\d,]+) tokens/.exec(row.getAttribute('aria-label'))[1].replaceAll(',', ''))))
        assert.equal(shown.reduce((sum, tokens) => sum + tokens, 0), 14200, 'the parts add up to the total')
        await capture('context')
        await act('Shorten now')
        await text('This conversation is shortened in part. Press Shorten now again to go on from there.').waitFor()
        await capture('context-in-part')
        more = false
        await key('Shorten now')
        await text('This conversation is shortened. The numbers change with the next reply.').waitFor()
        refuse = 'There is nothing to shorten in this conversation yet.'
        await key('Shorten now')
        await page.getByRole('alert').getByText(refuse).waitFor()
        await capture('context-refused')
        await page.keyboard.press('Escape')
        await text('14,200 of 64,000 tokens').waitFor({ state: 'detached' })
        await act('Context 22% full')
        await act('Memory settings for ' + bot.name)
        await page.waitForURL('**/crew/' + bot.id)

        // The summary is asked for only when a person opens it.
        await page.goto(`${origin}/chats/${thread.id}`)
        await act(/^Chat settings/)
        await act('Context')
        await button('Conversation summary').waitFor()
        assert.equal(summaries, 0)
        await key('Conversation summary')
        await page.getByText(/^No summary yet\. DroverHand writes one when this conversation is long enough/).waitFor()
        assert.equal(summaries, 1)
        await capture('summary-none')
        summary = { text: 'The person plans a walk on the north ridge.', messagesCovered: 12, updatedAt: '2026-12-22T12:00:00Z', serverWrites: true }
        await key('Conversation summary')
        await key('Conversation summary')
        await text('The person plans a walk on the north ridge.').waitFor()
        await capture('summary')

        // No ring when the size is not known, or when it is switched off on this device.
        ring = null
        await page.goto(`${origin}/chats/${thread.id}`)
        await button(/^Chat settings/).waitFor()
        await page.waitForLoadState('networkidle')
        assert.equal(await button(/^Context \d+% full$/).count(), 0)
        ring = { contextSize: 64000, percent: 81 }
        await page.reload()
        await button('Context 81% full').waitFor()
        await capture('ring-fuller')
        await page.goto(origin + '/settings')
        await act(/^Chat on this device/)
        const shows = page.getByRole('switch', { name: 'Show how full the context is' })
        await shows.scrollIntoViewIfNeeded()
        await capture('ring-switch')
        await shows.press('Space')
        await page.goto(`${origin}/chats/${thread.id}`)
        await button(/^Chat settings/).waitFor()
        await page.waitForLoadState('networkidle')
        assert.equal(await button(/^Context \d+% full$/).count(), 0)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkMemory(browser, process.env.DROVER_MEMORY_BUILD)
        console.log('Memory check passed.')
    } finally {
        await browser.close()
    }
}
