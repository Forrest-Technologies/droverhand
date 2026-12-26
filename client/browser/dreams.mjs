// What a bot tidied overnight: one line in its main conversation, the changes behind it, and the way back.
// Everything here is labeled sample data.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { everySize, skillHost } from './skillHost.mjs'

export async function checkDreams(browser, out) {
    await everySize(browser, overnight, out)
}

async function overnight(page, size) {
    let unread = true
    let refuse
    let held
    const quietHours = { start: '21:00', end: '07:00', timeZone: 'UTC' }
    const dreams = []
    const host = await skillHost(page, size, async ({ endpoint }) => {
        if (endpoint === '/bots/' + host.bot.id + '/dreams') return unread ? [{}, 503] : [{ dreams }]
        if (endpoint === '/me/initiative') return [{
            lead: { botId: host.bot.id, name: host.bot.name },
            level: 'draft', sources: ['conversations', 'notes'], quietHours, briefTime: '08:00',
            dailyBudget: { cost: null, tokens: null }, actAfterUntrusted: 'ask', mutedTopics: [], dreamApply: 'review',
            kinds: { morningBrief: true, headsUp: true, readyDraft: true }, botAllowed: true, deploymentAllowed: true, budgetSpent: false,
            spend: { cost: 0, currency: 'USD', inputTokens: 0, outputTokens: 0, hasUnpricedCalls: false },
            plan: [], changeFeeds: [], pausedUntil: null,
        }]
        const [, root, id, act] = endpoint.split('/')
        if (root !== 'dreams') return
        await held
        if (refuse) return [{ title: refuse }, 409]
        const dream = dreams.find(dream => dream.id === id)
        Object.assign(dream, act === 'undo' ? { status: 'undone', canUndo: false, undoUntil: null }
            : host.last().body.approved ? { status: 'applied', canUndo: true, undoUntil: '2026-12-30T08:00:00Z' } : { status: 'discarded' })
        return [dream]
    })
    const { origin, bot, thread, messages, errors, button, text, act, key, capture, last } = host
    const said = (role, position, words) => ({
        id: randomUUID(), threadId: thread.id, role, position, runId: randomUUID(),
        createdAt: new Date(Date.UTC(2026, 11, 21, 18, position)).toISOString(),
        ...role === 'user' ? { authorUserId: host.user.userId } : { runPrincipalUserId: host.user.userId },
        parts: [{ kind: 'text', text: words }],
    })
    messages.push(said('user', 1, 'I will send the sample trail map to Sam before Friday.'), said('assistant', 2, 'I can remind you on Thursday.'))
    const entry = (words, due = null) => ({ text: words, due })
    const dream = (line, over) => ({
        id: randomUUID(), status: 'waiting', line: `${bot.name} tidied its notes overnight: ${line}.`, leftOut: 0, kept: 0, unchanged: 4,
        tainted: false, canUndo: false, undoUntil: null, createdAt: '2026-12-22T02:00:00Z', decidedAt: null, ...over,
    })
    const first = dream('2 merged, 1 reworded, 1 retired, 1 new loop', { tainted: true, changes: [
        { kind: 'retired', list: 'upcoming', before: [entry('Order sample trail signs', '2026-11-02T09:00:00Z')], after: null, source: null },
        { kind: 'merged', list: null, before: [
            entry('Prefers trail reports before eight in the morning.'),
            entry('Wants the morning report early, and short enough to read on the way to the sample trailhead with one hand.'),
        ], after: entry('Wants a short trail report before eight in the morning.'), source: null },
        { kind: 'linked', list: 'loops', before: [
            entry('Send Sam the trail map.'), entry('Check that Sam has the route.'),
        ], after: null, source: null },
        { kind: 'reworded', list: 'goals', before: [entry('Do the north thing')], after: entry('Reopen the north sample trail in spring'), source: null },
        { kind: 'added', list: 'loops', before: [], after: entry('Send the sample trail map to Sam', '2026-12-24T17:00:00Z'),
            source: { threadId: thread.id, messageId: messages[0].id } },
    ] })
    const second = dream('1 retired', { createdAt: '2026-12-22T03:00:00Z', unchanged: 1, changes: [
        { kind: 'retired', list: null, before: [entry('Has a sample bus pass.')], after: null, source: null },
    ] })
    dreams.push(first)
    const changed = () => host.push('/stream', `data: ${JSON.stringify({ kind: 'thread.changed', threadId: thread.id })}\n\n`)
    const inView = locator => locator.scrollIntoViewIfNeeded()
    const card = page.getByRole('group', { name: `What ${bot.name} tidied overnight`, exact: true })
    try {
        // The conversation works without them, and says that they could not be read.
        await page.goto(origin + '/chats/' + thread.id)
        await text('Couldn’t check for overnight changes.').waitFor()
        await capture('dream-unread')
        unread = false
        await key('Check for overnight changes again')
        await text(first.line).waitFor()
        await text('Couldn’t check for overnight changes.').waitFor({ state: 'hidden' })
        await capture('dream-line')

        // Review shows every change in place. The new loop leads to the words behind it.
        await key('Review: ' + first.line)
        await card.waitFor()
        await inView(text('Apply these changes?'))
        await capture('dream-review')
        for (const name of ['Retired', 'Merged', 'Linked', 'Reworded', 'New']) await card.getByRole('group', { name, exact: true }).waitFor()
        await inView(button('Apply'))
        await capture('dream-buttons')
        await act('Go to message: Send the sample trail map to Sam')
        await text('Selected message').waitFor()

        // The way back finds the card as it was left.
        await act('Jump to latest')
        await card.waitFor()

        // A refusal says why, and keeps the card. Nothing can be pressed twice while an answer is under way.
        refuse = 'There is no room for these changes. Shorten or remove a note or a plan entry first.'
        await act('Apply')
        await page.getByRole('alert').getByText(refuse).waitFor()
        await inView(button('Apply'))
        await capture('dream-refused')
        refuse = ''
        const answering = Promise.withResolvers()
        held = answering.promise
        await act('Apply')
        await text('Applying…').waitFor()
        assert.ok(await button('Apply').isDisabled() && await button('Discard').isDisabled())
        answering.resolve()
        await text('Applied').waitFor()
        assert.deepEqual(last(), { method: 'POST', endpoint: `/dreams/${first.id}/decision`, body: { approved: true } })
        assert.ok(await page.evaluate(() => document.activeElement.getAttribute('aria-label')) === 'Applied')
        await capture('dream-applied')

        // What was applied stays in reach, with the time that it can be undone.
        await key('Show changes: ' + first.line)
        await card.getByText(/^You can undo this until /).waitFor()
        assert.equal(await button('Apply').count(), 0)
        await inView(card.getByText(/^You can undo this until /))
        await capture('dream-applied-changes')
        await key('Undo: ' + first.line)
        await text('Changes undone').waitFor()
        assert.equal(last().endpoint, `/dreams/${first.id}/undo`)
        await capture('dream-undone')

        // A signal brings the next one, with an edit made since left out. A discard changes nothing.
        dreams.push(Object.assign(second, { leftOut: 1 }))
        Object.assign(first, { kept: 1 })
        await changed()
        await text('1 change left out, because the entry was edited since.').waitFor()
        await text('1 change stayed, because the entry was edited since.').waitFor()
        await act('Review: ' + second.line)
        await inView(button('Discard'))
        await capture('dream-edited')
        await act('Discard')
        await text('Discarded').waitFor()
        assert.deepEqual(last().body, { approved: false })
        Object.assign(second, { status: 'waiting', leftOut: 0 })
        await changed()
        await button('Review: ' + second.line).waitFor()
        second.status = 'closed'
        await changed()
        await text('The notes or the plan changed since.').waitFor()
        await text('Closed').waitFor()
        // No outcome runs past the edge of a phone.
        for (const words of ['Closed', 'Changes undone', 'The notes or the plan changed since.']) {
            const box = await text(words).boundingBox()
            assert.ok(box.x >= 0 && box.x + box.width <= page.viewportSize().width, words)
        }
        await capture('dream-closed')

        // A side conversation has none.
        thread.isMain = false
        await page.reload()
        await text(messages[0].parts[0].text).first().waitFor()
        assert.equal(await text(first.line).count(), 0)

        // The choice sits with the initiative settings, and says when it happens. Without quiet hours there is no night.
        const nightly = 'During quiet hours, your lead updates your plan automatically. You have 7 days to undo changes.'
        await page.goto(`${origin}/crew/${bot.id}/initiative`)
        await act('Edit settings')
        await text(nightly).waitFor()
        await inView(text(nightly))
        await capture('dream-setting')
        quietHours.end = quietHours.start
        await page.reload()
        await act('Edit settings')
        await text('Set quiet hours so your lead can review the day.').waitFor()
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}
