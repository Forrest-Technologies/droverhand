// Signed-in, loopback sample only. Each layout gets a fresh chat and independent decisions.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkConversationCards(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            try {
                await checkCards(await context.newPage(), origin, width, colorScheme)
            } finally {
                await context.close()
            }
        }
    }
}

async function checkCards(page, origin, width, colorScheme) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const text = name => page.getByText(name, { exact: true })
    const enabled = name => page.getByRole('button', { name, exact: true, disabled: false })
    const act = name => width === 360 ? enabled(name).tap() : enabled(name).press('Enter')
    const alternate = name => width === 360 ? enabled(name).press('Space') : enabled(name).click()
    const history = page.getByTestId('chat-history')
    const fit = async label => {
        await history.getByText(label, { exact: true }).waitFor()
        assert.ok(await history.evaluate(node => node.scrollWidth <= node.clientWidth + 1 &&
            [...node.querySelectorAll('[role=button],[role=switch]')].every(item => {
                const box = item.getBoundingClientRect()
                return box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44
            })), label)
    }
    const createdAt = '2026-12-19T11:00:00Z'
    const bot = { id: randomUUID(), name: 'Sample planner', handle: 'sample-planner', status: 'ready', model: 'sample' }
    const main = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, lastActivityAt: createdAt }
    const side = { ...main, isMain: false, id: randomUUID(), title: 'Sample draft' }
    const base = '/api/spaces/space-sample-1844'
    const root = base + '/threads/' + main.id
    const draft = base + '/threads/' + side.id
    const message = (text, position = 1) => ({
        id: randomUUID(), role: 'assistant', createdAt, position, parts: [{ kind: 'text', text }],
    })
    const outreach = { kind: 'open_loop', state: 'sent', feedback: null, draftThreadId: null, approval: null }
    const reminder = { ...message('The sample meeting is tomorrow. Do you still need the notes?'), outreach }
    const approval = { toolCallId: randomUUID(), state: 'pending',
        arguments: JSON.stringify({ subject: 'Sample agenda', body: 'Sample-redacted-'.repeat(9) }) }
    const note = { ...message('I drafted a reply about the sample agenda.'),
        outreach: { ...outreach, kind: 'draft_ready', approval, draftThreadId: side.id } }
    const sentence = 'Always ask before sending meeting notes to recipients outside our organization.'
    const instruction = { ...message('Thanks for the summary. ' + sentence, 2),
        role: 'user', authorUserId: 'user-sample-1844' }
    const rule = { id: randomUUID(), messageId: instruction.id, botId: bot.id, sentence,
        whatItDoes: 'Before a tool that changes something. Asks you.', status: 'waiting', allBots: false }
    const runId = randomUUID()
    let messages = []
    let reads = 0
    let fail = true
    let historyFailure = false
    const feedback = []
    const dismissals = []
    const answers = []
    const approvals = []
    const saving = Promise.withResolvers()
    const checking = Promise.withResolvers()
    const leaving = Promise.withResolvers()
    let delay = false
    await page.route('**/api/spaces/*/**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === base + '/bots') return reply([bot])
        if (path === base + '/threads') return reply([main, side])
        if (path === root || path.endsWith('/main-thread')) return reply(main)
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path === draft) return reply(side)
        if (path === draft + '/messages/page') return reply({ messages: [message('Sample side conversation')] })
        if (path === root + '/messages/page') {
            reads++
            if (historyFailure) {
                historyFailure = false
                return reply({ title: 'Sample error' }, 503)
            }
            if (note.outreach.feedback) await checking.promise
            return reply({ messages, hasEarlier: false })
        }
        if (path === root + '/messages') {
            assert.equal(request.postDataJSON().text, instruction.parts[0].text)
            main.activeRunId = runId
            messages = [instruction]
            return reply({ message: instruction, run: { id: runId } })
        }
        if (path === base + '/runs/' + runId + '/events') {
            instruction.suggestion = rule
            const frame = (seq, type, value) => 'id: ' + seq + '\nevent: ' + type + '\ndata: ' +
                JSON.stringify({ seq, runId, type, data: JSON.stringify(value) }) + '\n\n'
            return route.fulfill({ contentType: 'text/event-stream', body:
                frame(1, 'rule.suggested', { messageId: instruction.id, suggestionId: rule.id, sentence: 'Unsafe notice' }) +
                frame(2, 'message.delta', { kind: 'text', text: 'Sample reply' }) })
        }
        if (path === base + '/runs/' + runId) return reply({ status: 'running', lastEventSeq: 2 })
        if (path.endsWith('/outreach/feedback')) {
            const item = messages[0]
            assert.equal(path, root + '/messages/' + item.id + '/outreach/feedback')
            assert.equal(request.method(), 'PUT')
            feedback.push(request.postDataJSON().feedback)
            if (fail) {
                fail = false
                return reply({ title: 'Sample feedback failed. Try again.' }, 503)
            }
            await saving.promise
            if (delay) await leaving.promise
            item.outreach.feedback = feedback.at(-1)
            return reply({ ...item.outreach, approval: null })
        }
        if (path === root + '/messages/' + reminder.id + '/outreach/dismiss') {
            dismissals.push(request.postDataJSON())
            outreach.state = 'dismissed'
            return reply(outreach)
        }
        if (path === base + '/tool-calls/' + approval.toolCallId + '/decision') {
            approvals.push(request.postDataJSON())
            historyFailure = true
            approval.state = approvals.at(-1).approved ? 'approved' : 'denied'
            return reply({ id: runId, rootRunId: runId, botId: bot.id, threadId: side.id,
                status: 'queued', attempt: 1 })
        }
        if (path === base + '/rule-suggestions/' + rule.id + '/answer') {
            const body = request.postDataJSON()
            answers.push(body)
            if (colorScheme === 'light' && answers.length === 1) {
                rule.status = 'declined'
                return reply({ title: 'This suggestion was already declined.' }, 409)
            }
            rule.status = body.answer === 'yes' ? 'added' : 'declined'
            rule.allBots = body.allBots
            return reply(rule)
        }
        return route.continue()
    })
    await page.goto(origin)
    const open = () => button(/^Sample planner/).first().click()
    if (width === 360) await open()
    await fit('Start a chat with Sample planner')
    assert.equal(await button('Useful').count(), 0)
    assert.equal(await button('Decline').count(), 0)
    messages = [reminder]
    await act('Reload conversation')
    await fit('On its own')
    await act('Useful')
    await fit('Couldn’t save your feedback. Try again.')
    assert.equal(await text('Sample feedback failed. Try again.').count(), 0)
    await alternate('Useful')
    await fit('Saving…')
    assert.ok(await button('Less of this').isDisabled())
    saving.resolve()
    await act('Clear feedback for “Useful”')
    await button('Clear feedback for “Useful”').waitFor({ state: 'hidden' })
    await alternate('Less of this')
    await button(/^Clear feedback/).waitFor()
    assert.deepEqual(feedback, ['useful', 'useful', null, 'less_of_this'])
    const stop = colorScheme === 'dark'
    await act(stop ? 'Stop reminding me about this' : 'Not now')
    await fit('Reminder dismissed')
    assert.deepEqual(dismissals, [{ stopReminding: stop }])
    messages = [note]
    await button('Reload conversation').click()
    await fit('Review draft')
    await fit('Sample agenda')
    await fit('Sample-redacted-'.repeat(9))
    assert.equal(await text(approval.arguments).count(), 0)
    await act('Show technical details')
    await fit(approval.arguments)
    await alternate('Hide technical details')
    assert.equal(await text(approval.arguments).count(), 0)
    await alternate('Useful')
    await fit('Checking the conversation…')
    assert.equal(await button('Approve once').count(), 1)
    checking.resolve()
    const approve = colorScheme === 'dark'
    await act(approve ? 'Approve once' : 'Deny')
    await text('Couldn’t check the result. Reload the conversation before responding again.').waitFor()
    assert.ok(await button('Approve once').isDisabled())
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.startsWith('Couldn’t check the result'))
    assert.equal(await button('Reload conversation').count(), 1)
    await alternate('Reload conversation')
    await fit(approve ? 'Draft approved' : 'Draft denied')
    await button('Reload conversation').and(page.locator(':focus')).waitFor()
    assert.deepEqual(approvals, [{ approved: approve }])
    assert.equal(await button('Approve once').count(), 0)
    const before = reads
    await page.getByTestId('chat-composer').fill(instruction.parts[0].text)
    await act('Send')
    await fit('Suggested rule')
    assert.equal(await text('Unsafe notice').count(), 0)
    assert.equal(reads, before + 1)
    assert.equal(answers.length, 0)
    const scope = page.getByRole('switch', { name: 'Apply to all bots in this space' })
    assert.equal(await scope.isChecked(), false)
    await scope.press('Space')
    await button('Add for all bots').waitFor()
    await alternate('Decline')
    await fit('Rule declined')
    await act('Review again')
    assert.equal(await scope.isChecked(), false)
    const allBots = colorScheme === 'dark'
    if (allBots) await scope.click()
    const add = allBots ? 'Add for all bots' : 'Add for this bot'
    // Reopening the card expands the history and scrolls it to the latest reply.
    if (width === 360) await enabled(add).tap({ trial: true })
    await act(add)
    await fit(allBots ? 'Rule added for all bots in this space.' : 'Rule added for this bot.')
    assert.deepEqual(answers, [{ answer: 'no', allBots: false }, { answer: 'yes', allBots }])
    delete main.activeRunId
    messages = [{ ...instruction, id: randomUUID() }]
    messages[0].suggestion = { ...rule, id: randomUUID(), messageId: messages[0].id,
        status: 'closed', closedReason: 'no_longer_editor' }
    await act('Reload conversation')
    await fit('Suggestion closed. You can no longer edit these rules.')
    assert.equal(await button('Review again').count(), 0)
    assert.equal(await button('Add for this bot').count(), 0)
    approval.state = 'pending'
    messages = [note]
    await button('Reload conversation').click()
    await act('Open side chat')
    await fit('Sample side conversation')
    if (width === 360) await button('Back to chats').click()
    await open()
    delay = true
    await act('Less of this')
    await fit('Saving…')
    if (width === 360) await button('Back to chats').click()
    await button(/^Sample draft/).first().click()
    await fit('Sample side conversation')
    const response = page.waitForResponse(r => r.url().endsWith('/outreach/feedback'))
    leaving.resolve()
    await response
    assert.equal(await button(/^Clear feedback/).count(), 0)
    assert.deepEqual(errors, [])
}
