// Uses only the signed-in loopback sample from run.mjs. No deployed account or external link is opened.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkRichChat(browser, origin, storageState, capture) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            const page = await context.newPage()
            try {
                await exercise(page, origin, width, colorScheme, capture)
            } catch (error) {
                console.error(width, colorScheme, await page.locator('body').innerText())
                throw error
            } finally {
                await context.close()
            }
        }
    }
}

async function exercise(page, origin, width, mode, capture) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const user = 'user-sample-1844'
    const createdAt = '2026-12-20T12:00:00Z'
    const planner = { id: randomUUID(), name: 'Sample planner', status: 'ready', handle: 'planner', model: 'sample' }
    const helper = { ...planner, id: randomUUID(), name: 'Sample reviewer', handle: 'reviewer' }
    const main = { id: randomUUID(), botId: planner.id, isMain: true, isShared: false, lastActivityAt: createdAt }
    const child = { ...main, id: randomUUID(), botId: helper.id, isMain: false }
    const root = '/api/spaces/space-sample-1844'
    const source = root + '/threads/' + main.id
    const destination = root + '/threads/' + child.id
    const incoming = { ...child, id: randomUUID(), botId: planner.id }
    const incomingPath = root + '/threads/' + incoming.id
    const run = randomUUID()
    const childRun = randomUUID()
    const row = (role, parts, position, thread = main) => ({
        id: randomUUID(), role, parts, createdAt, position, threadId: thread.id,
        runId: thread === main ? run : childRun, runPrincipalUserId: user,
    })
    const pair = (id, spec, thread = main, toolName = 'conversation_show', args = {}) => [
        row('assistant', [{ kind: 'tool_call', toolCallId: id, toolName, arguments: JSON.stringify(args) }], 1, thread),
        row('tool', [{ kind: 'tool_result', toolCallId: id, isError: false, result: JSON.stringify(spec) }], 2, thread),
    ]
    const form = randomUUID()
    const multiple = randomUUID()
    const quick = randomUUID()
    const choice = { kind: 'choices', title: 'What belongs in the report?', multiple: true,
        choices: ['Findings', 'Next steps', 'R'.repeat(115)] }
    const replies = { kind: 'replies', title: 'Include the appendix?', replies: ['Include it', 'Leave it out'] }
    const question = { kind: 'form', title: 'Schedule a review', fields: [
        { name: 'day', label: 'Review date', type: 'date', required: true },
        { name: 'count', label: 'Readers', type: 'number', min: 1, max: 12 },
        { name: 'place', label: 'Location', type: 'choice', options: ['Office', 'Online'] },
        { name: 'notes', label: 'Notes', type: 'text' },
    ] }
    const answers = []
    const pause = Promise.withResolvers()
    const hold = Promise.withResolvers()
    const task = 'Check the sample report for missing totals.'
    const answer = 'The sample report includes all totals.'
    const delegation = randomUUID()
    const from = randomUUID()
    const note = { fromBotId: from, fromBotName: 'Sample lead', toBotId: planner.id, task, outcome: 'done',
        answer, answerCut: true, childRunId: randomUUID(), delegationThreadId: incoming.id }
    const work = [row('user', [{ kind: 'text', text: task }], 1, child),
        row('assistant', [{ kind: 'text', text: 'Sample review notes' }], 2, child),
        ...pair(randomUUID(), replies, child)]
    let messages = []
    let childReads = 0
    let active
    let failRead = false
    await page.route('**/api/spaces/*/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        const path = url.pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === root + '/bots') return reply([planner, helper])
        if (path === root + '/threads') return reply([main])
        if (path.endsWith('/main-thread') || path === source) return reply(main)
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path === source + '/messages/page') {
            if (failRead) {
                failRead = false
                return reply({ title: 'Sample read failed.' }, 503)
            }
            return reply({ messages, hasEarlier: false })
        }
        if (path === source + '/messages') {
            const body = req.postDataJSON()
            answers.push(body)
            if (answers.length === 1) return reply({ title: 'Untrusted response' }, 400)
            if (answers.length === 2) await pause.promise
            if (answers.length === 5) return reply({ title: 'Untrusted response' }, 403)
            if (answers.length === 6) return reply({ title: 'Untrusted response' }, 404)
            if (answers.length === 3) {
                failRead = true
                return reply({ title: 'Untrusted response' }, 409)
            }
            const message = { ...row('user', [{ kind: 'text', text: 'Server recorded the sample answer' },
                { kind: 'answer', answer: body.answer }], messages.length + 1), authorUserId: user, runId: null }
            messages.push(message)
            active = randomUUID()
            return reply({ message, run: { id: active } })
        }
        if (path === root + '/runs/' + active + '/events') {
            const event = { seq: 1, runId: active, type: 'run.completed', data: '{"status":"completed"}' }
            return route.fulfill({ contentType: 'text/event-stream', body: 'id: 1\ndata: ' + JSON.stringify(event) + '\n\n' })
        }
        if (path === source + '/tool-events') {
            assert.equal(url.searchParams.get('runs'), run)
            const event = (type, data, seq) => ({ type, runId: run, seq, data: JSON.stringify({ toolCallId: delegation, ...data }) })
            return reply([event('tool.requested', { toolName: 'delegate' }, 1),
                event('delegation.started', { childThreadId: child.id, childBotId: helper.id, childRunId: childRun }, 2)])
        }
        if (path.startsWith(incomingPath)) {
            assert.equal(req.method(), 'GET')
            if (path === incomingPath) return reply(incoming)
            assert.equal(path, incomingPath + '/messages/page')
            return reply({ messages: [{ ...row('assistant', [{ kind: 'text', text: 'Full sample answer' }], 1, incoming),
                runId: note.childRunId }] })
        }
        if (path.startsWith(destination)) {
            assert.equal(req.method(), 'GET')
            if (path === destination) return reply(child)
            assert.equal(path, destination + '/messages/page')
            childReads++
            if (childReads === 1) {
                await hold.promise
                return reply({ title: 'Untrusted response' }, 403)
            }
            return reply({ messages: childReads === 2 ? [] : work })
        }
        return route.continue()
    })
    const button = name => page.getByRole('button', { name, exact: true, disabled: false })
    const text = name => page.getByText(name, { exact: true })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const input = name => page.getByRole('textbox', { name, exact: true })
    const view = async (rows, title) => {
        messages = rows
        await act('Reload conversation')
        await text(title).waitFor()
    }
    const fit = async label => {
        const history = page.getByTestId('chat-history')
        assert.ok(await history.evaluate(node => node.scrollWidth <= node.clientWidth + 1 &&
            [...node.querySelectorAll('[role=button],input,textarea')].every(item => {
                const box = item.getBoundingClientRect()
                return box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44
            })), label)
        await capture?.(page, width + '-' + mode + '-' + label)
    }
    await page.goto(origin)
    if (width === 360) await page.getByRole('button', { name: /^Sample planner/ }).first().tap()
    await text('Start a chat with Sample planner').waitFor()
    const composer = page.getByTestId('chat-composer')
    await composer.fill('Sample draft to keep')
    await view(pair(form, question), question.title)
    await act('Send answer')
    await text('Enter a value for “Review date”.').waitFor()
    await input('Review date').fill('2026-12-22')
    await input('Readers').fill('3')
    await alternate('Choose Something else')
    await input('Another answer for Location').fill('Library')
    await input('Another answer for Location').press('Control+Enter')
    await input('Notes').fill('Sample notes')
    await fit('form')
    assert.deepEqual(answers, [])
    await act('Send answer')
    await text('Check your answer and try again.').waitFor()
    assert.equal(await input('Another answer for Location').inputValue(), 'Library')
    await alternate('Send answer')
    await text('Sending answer…').waitFor()
    assert.equal(await button('Send answer').count(), 0)
    pause.resolve()
    await text('Answered').waitFor()
    await page.getByTestId('chat-history').getByText('Server recorded the sample answer', { exact: true }).waitFor()
    const body = { answer: { toolCallId: form, values: { day: '2026-12-22', count: '3', place: 'Library',
        notes: 'Sample notes' }, otherFields: ['place'] } }
    assert.deepEqual(answers, [body, body])
    assert.equal(await composer.inputValue(), 'Sample draft to keep')
    await view(pair(multiple, choice), choice.title)
    await act('Choose Next steps')
    await alternate('Choose Something else')
    await input('Your answer').fill('Summary')
    await fit('choices')
    await act('Send answer')
    await button('Try again').waitFor()
    assert.equal(await button('Send answer').count(), 0)
    assert.deepEqual(answers[2], { answer: { toolCallId: multiple, choices: [1], text: 'Summary' } })
    messages = pair(quick, replies)
    await alternate('Try again')
    await act('Choose Include it')
    assert.equal(answers.length, 3)
    await alternate('Send answer')
    await text('Answered').waitFor()
    assert.deepEqual(answers[3], { answer: { toolCallId: quick, choices: [0] } })
    await view([...pair(randomUUID(), { kind: 'table', title: 'Review schedule', columns: ['Topic', 'Owner'],
        rows: [['S'.repeat(185), 'Sample reviewer']] }),
        ...pair(randomUUID(), { kind: 'checklist', title: 'Review tasks', items: [{ label: 'Cross-check totals', state: 'doing' }] }),
        ...pair(randomUUID(), { kind: 'future', fallback: 'Sample plain text fallback' }),
        ...pair(randomUUID(), { kind: 'board', title: 'Review progress', figures: [{ label: 'Reviewed', value: '3', state: 'ok' }],
            states: [{ label: 'Missing totals', state: 'attention' }],
            rows: [{ label: 'Report', link: 'https://sample.example/report' }, { label: 'Draft', link: 'javascript:alert(1)' }] })],
        'Review progress')
    await text('Sample plain text fallback').waitFor()
    await text('Doing').waitFor()
    await text('Needs attention').waitFor()
    await text('Review schedule').scrollIntoViewIfNeeded()
    await fit('table')
    await text('Review progress').scrollIntoViewIfNeeded()
    await fit('board')
    await act('Review link to sample.example')
    await alternate('Close link review')
    await view(pair(delegation, answer, main, 'delegate', { task, bot_id: helper.id }), 'Asked Sample reviewer')
    await act('Show details for Asked Sample reviewer')
    await text(task).waitFor()
    await button('Open delegated work').waitFor()
    await fit('handoff')
    await alternate('Open delegated work')
    await text('Loading delegated work…').waitFor()
    hold.resolve()
    await text('This work is unavailable. Return to the conversation.').waitFor()
    await act('Reload delegated work')
    await text('No messages yet. Reload the work to check again.').waitFor()
    await alternate('Reload delegated work')
    await text('Sample review notes').waitFor()
    await capture?.(page, width + '-' + mode + '-work')
    await page.getByRole('dialog').waitFor()
    assert.equal(await page.getByRole('dialog').getByRole('textbox').count(), 0)
    assert.equal(await button('Send answer').count(), 0)
    assert.equal(await text('Untrusted response').count(), 0)
    await act('Close delegated work')
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    assert.ok(await button('Open delegated work').evaluate(node => node === document.activeElement))
    assert.equal(await composer.inputValue(), 'Sample draft to keep')
    await view([row('assistant', [{ kind: 'handoff', handoff: note },
        { kind: 'text', text: 'Sample lead asked: ' + task + '\nDone.\nAnswer: ' + answer + ' (cut at the stored limit)' }], 1)], 'Sample lead asked')
    await alternate('Show details for Sample lead asked')
    await text('Open the delegated work to read the full answer.').waitFor()
    assert.equal(await page.getByText(/cut at the stored limit/).count(), 0)
    await act('Open delegated work')
    await text('Full sample answer').waitFor()
    await alternate('Close delegated work')
    assert.equal(answers.length, 4)
    for (const refusal of ['You can’t answer this card.', 'This card is unavailable.']) {
        await view(pair(randomUUID(), replies), replies.title)
        await act('Choose Leave it out')
        await alternate('Send answer')
        await text(refusal).waitFor()
        assert.equal(await button('Send answer').count(), 0)
    }
    assert.equal(answers.length, 6)
    assert.equal(await text('Untrusted response').count(), 0)
    assert.deepEqual(errors, [])
}
