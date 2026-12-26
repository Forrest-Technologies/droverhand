// Sample messages and a scripted account. No model or connected mail service.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { everySize, skillHost } from './skillHost.mjs'

export async function checkLeadActivity(browser, out) {
    await everySize(browser, activity, out)
}

async function activity(page, size) {
    const at = '2026-12-22T12:00:00Z'
    const dream = randomUUID()
    const settings = {
        level: 'draft', sources: ['conversations', 'notes'], briefTime: '08:00',
        quietHours: { start: '21:00', end: '07:00', timeZone: 'UTC' },
        dailyBudget: { cost: 5, tokens: null }, actAfterUntrusted: 'ask', mutedTopics: ['weather'],
        kinds: { morningBrief: true, headsUp: true, readyDraft: true }, dreamApply: 'review',
        botAllowed: true, deploymentAllowed: true, budgetSpent: false, plan: [], changeFeeds: [],
        spend: { cost: 0, currency: 'USD', inputTokens: 0, outputTokens: 0, hasUnpricedCalls: false },
    }
    const items = Array.from({ length: 200 }, (_, i) => ({
        id: randomUUID(), title: 'Check sample trail permit ' + (i + 1), noticedBy: 'Sample scout',
        kind: 'promise', state: 'open', due: at, nextCheckAt: at,
        sources: [{ label: 'Source no longer available', threadId: null, messageId: null }],
    }))
    const lines = items.map((item, i) => ({
        id: randomUUID(), kind: i ? 'pass' : 'dream', at, bot: 'Sample scout', reason: 'Sample check ' + (i + 1),
        costs: [{ currency: 'USD', amount: 0.001, unpriced: false }], items: [],
        messageId: null, threadId: null, dreamId: i ? null : dream,
    }))
    let empty = true
    const host = await skillHost(page, size, ({ endpoint, method, query, body }) => {
        if (endpoint === '/threads/' + host.thread.id + '/messages/' + host.messages[1].id + '/outreach/feedback') {
            assert.equal(method, 'PUT')
            Object.assign(host.messages[1].outreach, body)
            return [host.messages[1].outreach]
        }
        if (endpoint === '/me/initiative') {
            if (method === 'PUT') Object.assign(settings, body)
            return [settings]
        }
        if (endpoint === '/me/initiative/activity') {
            if (query.has('messageId')) return [{ items: [], activity: [{
                ...lines[1], kind: 'open_loop', reason: 'The permit is due today.', items: [items[0]],
            }] }]
            const view = query.get('view')
            if (empty) return [{ items: [], activity: [] }]
            if (view === 'quiet') return [{ items: [], activity: [{ ...lines[1], kind: 'quiet', reason: 'You muted this topic.' }] }]
            return [{ items: view === 'open' ? items : [], activity: view === 'open' ? [] : lines }]
        }
        if (endpoint === '/me/plan') return [items.map(item => ({
            id: item.id, list: 'loops', text: item.title, due: at, source: 'bot', updatedAt: at,
        }))]
        if (endpoint === '/me/plan/' + items[0].id + '/done' || (endpoint === '/me/plan/' + items[0].id && method === 'DELETE')) {
            items.shift()
            return [null, 204]
        }
        if (endpoint === '/me/plan/' + items[0].id && method === 'PUT') {
            items[0].title = body.text
            return [{ ...body, id: items[0].id, source: 'bot', updatedAt: at }]
        }
        if (endpoint === '/dreams/' + dream + '/undo') {
            lines[0].dreamId = null
            return [{ id: dream, status: 'undone', line: 'Tidied one note.', changes: [], leftOut: 0,
                kept: 0, unchanged: 0, createdAt: at, undoUntil: null }]
        }
    })
    const { origin, bot, user, thread, messages, capture, key, act, button, text, errors } = host
    settings.lead = { botId: bot.id, name: bot.name }
    const message = (role, words) => ({
        id: randomUUID(), role, threadId: thread.id, createdAt: at, position: messages.length + 1,
        ...role === 'user' ? { authorUserId: user.userId } : { runPrincipalUserId: user.userId },
        parts: [{ kind: 'text', text: words }],
    })
    messages.push(message('user', 'Remind me about the permit.'))
    items[0].sources = [{ label: 'Open message', threadId: thread.id, messageId: messages[0].id }]
    messages.push({ ...message('assistant', 'The permit is due.'), outreach: {
        kind: 'heads_up', state: 'sent', feedback: null, draftThreadId: null, approval: null,
    } })
    messages.push(message('user', 'Stop telling me about permits.'))
    const open = 'What your lead is keeping track of'
    try {
        await page.goto(origin + '/chats/' + thread.id)
        await button('Apply change').waitFor()
        assert.deepEqual(settings.mutedTopics, ['weather'])
        await capture('steering')
        await key('Apply change')
        await text('Settings saved.').waitFor()
        assert.deepEqual(settings.mutedTopics, ['weather', 'permits'])
        await act('Why this?')
        await text('The permit is due today.').waitFor()
        await button('Open source for ' + items[0].title).waitFor()
        await capture('why')
        await key('Open source for ' + items[0].title)
        await text('Selected message').waitFor()
        messages.push(message('user', 'Less of this'))
        await page.reload()
        await button('Save feedback').waitFor()
        assert.equal(messages[1].outreach.feedback, null)
        await act('Save feedback')
        await text('Feedback saved.').waitFor()
        assert.equal(messages[1].outreach.feedback, 'less_of_this')
        messages.push(message('user', 'Only in the morning'))
        await page.reload()
        await button('Apply change').waitFor()
        assert.ok(!settings.kinds.morningOnly)
        await key('Apply change')
        await text('Settings saved.').waitFor()
        assert.equal(settings.kinds.morningOnly, true)
        await act('Bot menu for ' + bot.name)
        await page.getByText('Initiative', { exact: true }).last().click()
        await key(open)
        await text('Nothing to follow up on.').waitFor()
        await capture('open-empty')
        await key('Back')
        await key('On its own')
        await text('No activity yet.').waitFor()
        await capture('activity-empty')
        empty = false
        await key('Reload activity')
        await text('Sample check 1').waitFor()
        await capture('activity')
        for (let i = 0; i < 9; i++) await key('Show more')
        await text('Sample check 200').waitFor()
        await key('Undo overnight changes')
        await text('Overnight changes undone.').waitFor()
        assert.equal(lines[0].dreamId, null)
        await host.field('Quiet decisions only').press('Space')
        await text('You muted this topic.').waitFor()
        await capture('quiet')
        await key('Back')
        await key(open)
        await text(items[0].title).waitFor()
        await capture('open')
        for (let i = 0; i < 9; i++) await key('Show more')
        await text(items[199].title).waitFor()
        await key('Edit: ' + items[0].title)
        await host.field('Plan entry').fill('Review the permit')
        await key('Save item')
        await text('Review the permit').waitFor()
        await key('Mark done: Review the permit')
        await text('Marked done.').waitFor()
        await key('Dismiss: Check sample trail permit 2')
        await act('Confirm dismissal')
        await text('Item dismissed.').waitFor()
        assert.equal(items.length, 198)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}
