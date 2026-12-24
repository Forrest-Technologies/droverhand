// A skill a bot proposes: in a call that waits for an answer, and in a review once a conversation goes quiet.
// checkSkills in skills.mjs runs this. Everything here is labeled sample data.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { everySize, skillHost } from './skillHost.mjs'

export async function checkSkillProposals(browser, out) {
    await everySize(browser, proposals, out)
    await everySize(browser, reviews, out)
}

const words = {
    name: 'export-report',
    description: 'Exports the monthly sample report. Use when someone asks for the report, its numbers or the file.',
    steps: ['Open the sample reports page.', 'Choose last month.', 'Choose the region the person named.', 'Check that the total is there.',
        'Export the file.', 'Wait until the export is ready.', 'Open the file and look at the first row.', 'Give the file the month as its name.',
        'Post its link in the sample channel.', 'Say which month it covers.', 'Say when a region is missing.', 'Ask before exporting a second month.',
        'Never send the file by mail.', 'Stop after the third failed export.'].map((step, index) => `${index + 1}. ${step}`).join('\n'),
}
const older = { ...words, steps: words.steps.replace('Open the sample reports page.', 'Open the old sample address.') }

const said = (host, role, position, text, over) => ({
    id: randomUUID(), threadId: host.thread.id, role, position, runId: randomUUID(),
    createdAt: new Date(Date.UTC(2026, 11, 22, 12, position)).toISOString(),
    ...role === 'user' ? { authorUserId: host.user.userId } : { runPrincipalUserId: host.user.userId },
    parts: [{ kind: 'text', text }], ...over,
})

async function proposals(page, size) {
    let run, call, proposal, refuse
    let failing = true
    const loading = Promise.withResolvers()
    const frames = []
    const asked = new Map()
    const frame = (type, data) => {
        const seq = frames.length + 1
        frames.push(`id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify({
            seq, runId: run, type, createdAt: new Date().toISOString(), data: JSON.stringify(data) })}\n\n`)
        return frames.at(-1)
    }
    const ask = (toolName, over) => {
        call = randomUUID()
        proposal = { toolCallId: call, kind: 'new', state: 'waiting', canSave: true, skillId: null, values: words, before: null, ...over }
        asked.set(call, proposal)
        return frame('tool.requested', { toolCallId: call, toolName, title: 'Propose a skill', arguments: JSON.stringify(words) }) +
            frame('tool.approval_requested', { toolCallId: call })
    }
    const completed = outcome => frame('tool.completed', { toolCallId: call, outcome, isError: outcome !== 'completed', preview: '{}' })
    const host = await skillHost(page, size, async ({ endpoint, body }) => {
        if (endpoint === '/runs/' + run + '/events') return { contentType: 'text/event-stream', body: frames.join('') }
        if (endpoint === '/runs/' + run) return [{ status: 'running', lastEventSeq: frames.length }]
        if (endpoint === '/runs/waiting') return [{ calls: proposal.state === 'waiting' ? [{
            id: call, runId: run, rootRunId: run, threadId: host.thread.id, botId: host.bot.id, botName: host.bot.name, kind: 'approval',
            toolName: 'skill.propose', toolTitle: 'Propose a skill', since: new Date().toISOString(), arguments: JSON.stringify(words),
        }] : [] }]
        if (endpoint.endsWith('/skill-proposal')) {
            await loading.promise
            return failing ? [{}, 503] : [asked.get(endpoint.split('/')[2])]
        }
        if (endpoint === '/tool-calls/' + call + '/skill-decision') {
            if (refuse) return [{ title: refuse }, 409]
            const { approved, ...values } = body
            Object.assign(proposal, approved ? { state: 'saved', skillId: randomUUID(), values } : { state: 'declined' })
            return [proposal]
        }
        if (endpoint === '/skills/' + proposal?.skillId) return [{ id: proposal.skillId, ...proposal.values, document: '', botIds: [host.bot.id],
            updatedAt: '2026-12-22T12:00:00Z', trusted: false, missingKeys: [], files: [],
            origin: { source: 'bot', bot: host.bot.name, person: 'Sample owner', at: '2026-12-22T12:00:00Z' } }]
        if (endpoint === '/skills') return [{ skills: [], maxCharacters: null, maxSkills: null }]
    })
    const { origin, bot, thread, messages, errors, narrow, button, text, field, act, key, capture, last } = host
    const push = text => host.push('/runs/' + run + '/events', text)
    const card = page.getByRole('group', { name: `${bot.name} proposes a skill: ${words.name}`, exact: true })
    const inView = async locator => { await locator.scrollIntoViewIfNeeded() }
    try {
        messages.push(said(host, 'user', 1, 'Export the sample report, then keep how you did it.'))
        run = thread.activeRunId = messages[0].runId
        frame('run.started', { status: 'running' })
        ask('skill_propose')

        // Loading, failed, then the whole text in fields a person can edit.
        await page.goto(origin + '/chats/' + thread.id)
        await text('Loading the proposed skill…').waitFor()
        await capture('proposal-loading')
        loading.resolve()
        await text('Couldn’t load the proposed skill. Try again.').waitFor()
        await capture('proposal-unread')
        failing = false
        await act('Try again')
        await card.waitFor()
        await text('Save this as a skill?').waitFor()
        await text('Approval needed').waitFor()
        await text('A skill is kept as reference material. It gives the bot no new tool.').waitFor()
        assert.equal(await button('Approve once').count() + await button('Deny').count(), 0)
        assert.equal(await field('Steps').inputValue(), words.steps)
        assert.ok(await field('When to use it').evaluate(node => node.scrollHeight <= node.clientHeight + 1), 'The description is cut')
        assert.ok(await field('Steps').evaluate(node => node.scrollHeight > node.clientHeight), 'Long steps scroll in their field')
        await inView(text('Save this as a skill?'))
        await capture('proposal')
        await inView(button('Save skill'))
        await capture('proposal-buttons')

        // Every field is reached with Tab, and one line names the first that is empty.
        await field('Name').focus()
        for (const label of ['When to use it', 'Steps']) {
            await page.keyboard.press('Tab')
            assert.equal(await page.evaluate(() => document.activeElement.getAttribute('aria-label')), label)
        }
        await field('Name').fill('')
        await text('Enter a name.').waitFor()
        assert.ok(await button('Save skill').isDisabled())
        await field('Name').pressSequentially('Monthly Report')
        const edited = { name: 'monthly-report', description: words.description, steps: words.steps + '\n15. Thank the person.' }
        await field('Steps').fill(edited.steps)

        // A refusal keeps the fields, the buttons and every edit.
        refuse = 'Another skill is already named monthly-report.'
        await key('Save skill')
        await page.getByRole('alert').getByText(refuse).waitFor()
        assert.equal(await field('Name').inputValue(), edited.name)
        assert.equal(await field('Steps').inputValue(), edited.steps)
        await inView(button('Save skill'))
        await capture('proposal-failed')
        refuse = ''
        await act('Save skill')
        await text('Skill saved').waitFor()
        assert.deepEqual(last(), { method: 'POST', endpoint: `/tool-calls/${call}/skill-decision`, body: { approved: true, ...edited } })
        await capture('proposal-saved')
        await key('Open in Skills')
        await page.waitForURL(origin + '/connections/skills')
        await page.getByText(/^Proposed by Sample scout, approved by Sample owner on /).waitFor()
        await capture('proposal-in-library')

        // A change shows what differs, closed at first. A decline adds nothing.
        const saved = proposal
        frame('tool.approved', { toolCallId: call })
        completed('completed')
        messages.push(said(host, 'assistant', 2, '', { runId: run, parts: [{
            kind: 'tool_call', toolCallId: call, toolName: 'skill_propose', arguments: JSON.stringify(words) }] }))
        messages.push(said(host, 'tool', 3, '', { runId: run, parts: [{ kind: 'tool_result', toolCallId: call, isError: false,
            result: JSON.stringify({ saved: true, skill_id: saved.skillId, name: edited.name }) }] }))
        ask('skill_propose_change', { kind: 'change', skillId: saved.skillId, before: older })
        await page.goto(origin + '/chats/' + thread.id)
        await text('Change this skill?').waitFor()
        await text('Skill saved').waitFor()
        assert.equal(await text('Before').count(), 0)
        assert.equal(await button('What changed in Name').count() + await button('What changed in When to use it').count(), 0)
        await key('What changed in Steps')
        await page.getByRole('group', { name: 'Before', exact: true }).getByText(/Open the old sample address/).waitFor()
        await inView(text('Change this skill?'))
        await capture('proposal-change')
        await inView(page.getByRole('group', { name: 'Before', exact: true }))
        await capture('proposal-difference')
        await inView(button('Change skill'))
        await key('Decline')
        await text('Declined').waitFor()
        assert.deepEqual(last().body, { approved: false })
        await capture('proposal-declined')

        // Answered on another device: told by the run, and told by a refusal.
        await push(completed('denied') + ask('skill_propose'))
        await card.waitFor()
        Object.assign(proposal, { state: 'saved', skillId: randomUUID() })
        await push(frame('tool.approved', { toolCallId: call }))
        await card.waitFor({ state: 'hidden' })
        await page.waitForFunction(() => document.body.innerText.split('Skill saved').length === 3)
        await push(completed('completed') + ask('skill_propose'))
        await card.waitFor()
        refuse = 'This call is no longer waiting for an answer.'
        proposal.state = 'closed'
        await act('Save skill')
        await text('This proposal closed before anyone answered.').waitFor()
        refuse = ''
        await capture('proposal-closed')

        // Someone who cannot save reads all of it and has no button.
        await push(completed('cancelled') + ask('skill_propose', { canSave: false }))
        await text('An owner or admin of this space can save this.').waitFor()
        await card.getByText(/Never send the file by mail/).waitFor()
        assert.equal(await button('Save skill').count() + await button('Decline').count() + await card.locator('input,textarea').count(), 0)
        await inView(text('An owner or admin of this space can save this.'))
        await capture('proposal-reading')

        // The same card where every waiting request is listed.
        proposal.canSave = true
        await page.goto(origin + '/chats')
        await act('Runs')
        await act('Waiting for me')
        await act(/Propose a skill/)
        // A wide window still has the conversation open behind it.
        await card.last().waitFor()
        await capture('proposal-in-runs')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function reviews(page, size) {
    let unread = true
    let refuse
    const saves = []
    const host = await skillHost(page, size, async ({ endpoint, method, body }) => {
        if (endpoint === '/threads/' + host.thread.id + '/skill-proposals') return unread ? [{}, 503] : [{ proposals: fixes }]
        if (endpoint === '/skills') return [{ skills: [], maxCharacters: null, maxSkills: null,
            botsMayPropose: false, botsMayProposeAllowed: true }]
        if (endpoint === '/bots/' + host.bot.id + '/definition' && method === 'PUT') {
            saves.push(body)
            return [Object.assign(host.bot, body)]
        }
        const [, root, id, act] = endpoint.split('/')
        if (root !== 'skill-proposals') return
        if (refuse) return [{ title: refuse }, 409]
        const fix = fixes.find(fix => fix.id === id)
        const { approved, ...values } = body ?? {}
        if (act === 'undo') Object.assign(fix, { status: 'undone', canUndo: false })
        else Object.assign(fix, approved ? { status: 'applied', values, canUndo: true } : { status: 'discarded' }, { canDecide: false })
        return [fix]
    })
    const { origin, bot, thread, messages, errors, button, text, field, act, key, capture, last } = host
    messages.push(
        said(host, 'user', 1, 'Export the sample report.'),
        said(host, 'assistant', 2, 'The old address did not answer. The report is on the sample reports page now.'),
        said(host, 'user', 3, 'Right, it moved. Check the weather too.'),
        said(host, 'assistant', 4, 'It stays dry until six.'),
    )
    const fix = (kind, line, over) => ({
        id: randomUUID(), kind, status: 'waiting', line: `${bot.name} ${line}`, skillId: randomUUID(), values: words, before: null,
        messageIds: [messages[1].id], canDecide: true, canUndo: false, undoUntil: null, createdAt: '2026-12-22T12:20:00Z', decidedAt: null, ...over,
    })
    const change = fix('change', 'has a fix for export-report: the address moved.', { before: older })
    const fresh = fix('new', 'can keep how it checked the weather as a skill.', { skillId: null, values: { ...words, name: 'check-weather' } })
    const problem = fix('problem', 'had trouble with triage-sample-issues.', { values: null })
    const fixes = [change]
    const changed = () => host.push('/stream', `data: ${JSON.stringify({ kind: 'thread.changed', threadId: thread.id })}\n\n`)
    const inView = locator => locator.scrollIntoViewIfNeeded()
    try {
        // The conversation works without its fixes, and says that they could not be read.
        await page.goto(origin + '/chats/' + thread.id)
        await text('Couldn’t check for skill fixes.').waitFor()
        await capture('fix-unread')
        unread = false
        await key('Check for skill fixes again')
        await text(change.line).waitFor()
        await text('Couldn’t check for skill fixes.').waitFor({ state: 'hidden' })
        await capture('fix-line')

        // Review opens the card in place, with the message it is based on.
        await key('Review: ' + change.line)
        await text('Change this skill?').waitFor()
        await button('Go to message: ' + messages[1].parts[0].text).waitFor()
        await inView(text('Change this skill?'))
        await capture('fix-review')
        await act('What changed in Steps')
        await page.getByRole('group', { name: 'After', exact: true }).getByText(/Open the sample reports page/).waitFor()
        await inView(button('Change skill'))
        await capture('fix-buttons')
        await field('Name').fill('export-monthly')
        await act('Go to message: ' + messages[1].parts[0].text)
        await text(messages[1].parts[0].text).first().waitFor()
        assert.equal(await field('Name').inputValue(), 'export-monthly')
        refuse = 'Another skill is already named export-monthly.'
        await act('Change skill')
        await page.getByRole('alert').getByText(refuse).waitFor()
        assert.equal(await field('Name').inputValue(), 'export-monthly')
        await inView(button('Change skill'))
        await capture('fix-refused')
        refuse = ''
        await key('Change skill')
        await text('Skill changed').waitFor()
        assert.deepEqual(last(), { method: 'POST', endpoint: `/skill-proposals/${change.id}/decision`,
            body: { approved: true, ...words, name: 'export-monthly' } })
        await capture('fix-applied')

        // Undo never overwrites a later edit, and says so.
        refuse = 'This skill was edited after the change. Undoing would lose that edit.'
        await act('Undo: ' + change.line)
        await page.getByRole('alert').getByText(refuse).waitFor()
        await capture('fix-undo-refused')
        refuse = ''
        await key('Undo: ' + change.line)
        await text('Change undone').waitFor()
        assert.equal(await button('Undo: ' + change.line).count(), 0)
        assert.equal(last().endpoint, `/skill-proposals/${change.id}/undo`)
        await capture('fix-undone')

        // A signal brings the next one. A discard saves nothing.
        fixes.push(fresh)
        await changed()
        await key('Review: ' + fresh.line)
        await text('Save this as a skill?').waitFor()
        await inView(button('Save skill'))
        await act('Discard')
        await text('Discarded').waitFor()
        assert.deepEqual(last().body, { approved: false })
        await capture('fix-discarded')

        // After text from outside, the bot only says where to look.
        fixes.push(problem)
        await changed()
        await act('Review: ' + problem.line)
        await text('This conversation read text from outside, so the bot wrote no fix. Check the skill yourself.').waitFor()
        assert.equal(await button('Change skill').count() + await button('Save skill').count(), 0)
        await inView(button('Discard'))
        await capture('fix-problem')
        problem.status = 'closed'
        await changed()
        await text('The skill or the bot changed since, so this proposal is closed.').waitFor()
        await capture('fix-closed')

        // Someone who cannot decide reads it.
        fixes.splice(0, 3, { ...change, status: 'waiting', values: words, canDecide: false })
        await page.reload()
        await key('Review: ' + change.line)
        await text('An owner or admin of this space can save this.').waitFor()
        assert.equal(await button('Change skill').count() + await button('Discard').count(), 0)

        // When reviews happen, in the bot's own settings.
        Object.assign(bot.memorySettings, { skillReviewMinutes: null, skillReviewTurns: 4 })
        await page.goto(origin + '/crew/' + bot.id)
        await act(/^Memory and initiative/)
        await text('Reviews are off because this space does not let bots propose skills.').waitFor()
        const minutes = field('Minutes of quiet before a skill review')
        await inView(minutes)
        await capture('review-settings')
        await minutes.fill('0')
        await inView(field('Messages before a skill review'))
        await key('Save')
        await text('Choose from 1 minute to 1,440 minutes of quiet before a skill review.').first().waitFor()
        await capture('review-settings-refused')
        assert.equal(saves.length, 0)
        await minutes.fill('25')
        await field('Messages before a skill review').fill('')
        await Promise.all([
            page.waitForResponse(response => response.request().method() === 'PUT'),
            key('Save'),
        ])
        assert.deepEqual([saves[0].memorySettings.skillReviewMinutes, saves[0].memorySettings.skillReviewTurns], [25, null])
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}
