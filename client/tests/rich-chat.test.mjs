import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { answerBody, prepareAnswer, readCard } from '../src/agentCards.ts'
import { mentionedBot } from '../src/composerReferences.ts'
import { answerState, checkWork, liveCards, outgoing, showLiveCards } from '../src/richHistory.ts'
import { readActivity } from '../src/runDetail.ts'
import { activityOf, applyRunEvent, liveRun, projectHistory } from '../src/view.ts'

const thread = { id: randomUUID(), botId: randomUUID(), isMain: true }
const principal = randomUUID()
const call = randomUUID()
const runId = randomUUID()
const sibling = randomUUID()
const spec = { kind: 'choices', title: 'Review what?', choices: ['Budget', 'Agenda'], multiple: true }
const parse = value => readCard(call, JSON.stringify(value)).content
const message = (role, parts, extra) => ({
    id: randomUUID(), threadId: thread.id, runId, role, position: 1,
    runPrincipalUserId: principal, createdAt: '2026-12-20T12:00:00Z', parts, ...extra,
})
const source = id => ({ kind: 'tool_call', toolCallId: id, toolName: 'conversation_show',
    arguments: JSON.stringify({ ...spec, title: 'Never draw arguments' }) })
const result = id => ({ kind: 'tool_result', toolCallId: id, result: JSON.stringify(spec), isError: false })
const history = (messages, user = principal) => projectHistory(thread, { messages }, user).messages

test('only matched stored cards are interactive, including a sibling from the same run', () => {
    const rows = [
        message('assistant', [source(call), source(sibling), { kind: 'tool_call', toolName: 'other' }]),
        message('tool', [result(sibling), result(call)]),
        message('user', [{ kind: 'text', text: 'Budget' }, { kind: 'answer', answer: { toolCallId: call } }]),
    ]
    const messages = history(rows)
    const first = messages[0]
    const [answered, waiting] = first.cards
    assert.equal(answered.title, spec.title)
    assert.deepEqual(first.tools, ['other'])
    assert.equal(answerState(messages, first, answered, false), 'Answered')
    assert.equal(answerState(messages, first, waiting, false), undefined)
    assert.match(answerState(messages, first, waiting, true), /latest/)
    const other = history(rows, randomUUID())
    assert.equal(answerState(other, other[0], waiting, false), 'Read only')
    messages.push(message('user', [{ kind: 'text', text: 'Continue' }]))
    assert.equal(answerState(messages, first, waiting, false), 'Conversation moved on')
})

test('a routine’s report shows its card with its words, answerable in the main chat', () => {
    const rows = [
        message('user', [{ kind: 'text', text: 'Hello' }], { runId: null }),
        message('assistant', [{ kind: 'text', text: 'Two bookings are open.' }, source(call)], { scheduleId: randomUUID() }),
        message('tool', [result(call)]),
    ]
    const messages = history(rows)
    const report = messages[1]
    assert.equal(report.text, 'Two bookings are open.')
    assert.deepEqual(report.cards.map(card => card.title), [spec.title])
    assert.deepEqual(report.tools, [])
    assert.equal(answerState(messages, report, report.cards[0], false), undefined)
})

test('unrelated, duplicate, withheld, failed and cross-thread results cannot manufacture cards', () => {
    const asked = message('assistant', [source(call)])
    const shown = message('tool', [result(call)])
    for (const row of [{ ...shown, runId: randomUUID() }, { ...shown, withheld: true },
        { ...shown, parts: [result(sibling)] }, { ...shown, parts: [result(call), result(call)] },
        { ...shown, role: 'user' }])
        assert.equal(history([asked, row])[0].cards, undefined)
    const failed = { ...shown, parts: [{ ...result(call), isError: true }] }
    assert.equal(history([asked, failed])[0].cards[0].content.kind, 'fallback')
    assert.throws(() => history([asked, { ...shown, threadId: randomUUID() }]), /conversation changed/)
    assert.equal(history([{ ...asked, withheld: true }, shown])[0].cards, undefined)
    const voice = history([{ ...asked, runId: null }, { ...shown, runId: null }])
    assert.equal(answerState(voice, voice[0], voice[0].cards[0], false), 'Read only')
})

test('board links show a real HTTPS destination, never credentials, schemes or disguised hosts', () => {
    const bad = ['https://name@other.test', 'https://good.test\\@other.test', 'javascript:alert(1)',
        'https://good.test%40other.test', 'https://good.test:0', 'https://other.test/\u202e', 'http://other.test']
    const board = parse({ kind: 'board', title: 'Review', figures: [{ label: 'Left', value: '1' }],
        rows: [...bad, 'https://example.test/info'].map(link => ({ label: 'Address', link })) })
    assert.equal(board.kind, 'board')
    assert.ok(board.rows.slice(0, -1).every(row => !row.link))
    assert.equal(board.rows.at(-1).link.site, 'example.test')
    assert.equal(parse({ kind: 'checklist', title: 'Review', items: [{ state: 'doing', label: 'Plan' }] }).kind, 'checklist')
    assert.equal(parse({ kind: 'table', title: 'Totals', columns: ['Count'], rows: [['1']] }).kind, 'table')
})

test('invalid or unfamiliar cards fall back to plain text without exposing arbitrary JSON', () => {
    const field = { name: 'location', label: 'Location', type: 'text' }
    for (const invalid of [{ kind: 'unknown' }, { ...spec, multiple: 'true' },
        { ...spec, choices: ['One', 'one'] }, { ...spec, choices: ['One', 'Two\u202e'] },
        { kind: 'form', fields: [field, field] }, { kind: 'form', fields: [{ ...field, label: 'Password' }] },
        { kind: 'form', fields: [{ ...field, name: '__proto__' }] },
        { kind: 'table', columns: ['A'], rows: [['A', 'B']] }, { kind: 'checklist', items: [{}] }]) {
        const card = readCard(call, JSON.stringify({ title: 'Sample', ...invalid, fallback: 'Readable text', extra: 'hidden' }))
        assert.equal(card.title, 'Readable text')
        assert.equal(card.content.kind, 'fallback')
        assert.doesNotMatch(JSON.stringify(card), /hidden/)
    }
    assert.equal(readCard(call, 'broken').content.kind, 'fallback')
})

test('choices and replies send indexes, and only a deliberate alternative adds text', () => {
    const draft = { selected: [1], other: ' Summary ', fields: new Map() }
    assert.deepEqual(prepareAnswer(call, parse(spec), draft), { toolCallId: call, choices: [1], text: 'Summary' })
    const quick = parse({ kind: 'replies', title: 'Ready?', replies: ['Yes', 'No'] })
    assert.equal(typeof prepareAnswer(call, quick, draft), 'string')
    assert.deepEqual(prepareAnswer(call, quick, { ...draft, other: undefined }), { toolCallId: call, choices: [1] })
    for (const invalid of [{ choices: [1, 1] }, { choices: [-1] }, { choices: ['0'] }, { choices: [] },
        { choices: [0], values: { a: 'b' } }, { values: { a: 'b' }, otherFields: ['missing'] }])
        assert.throws(() => answerBody({ toolCallId: call, ...invalid }))
})

test('forms validate dates, bounds, required fields and explicit alternative values', () => {
    const form = parse({ kind: 'form', title: 'Plan', fields: [
        { name: 'day', label: 'Day', type: 'date', required: true },
        { name: 'count', label: 'Count', type: 'number', min: 0, max: 2 },
        { name: 'location', label: 'Location', type: 'choice', options: ['Office', 'Library'] },
        { name: 'note', label: 'Note', type: 'text' },
    ] })
    const fields = new Map()
    const answer = () => prepareAnswer(call, form, { fields, selected: [] })
    assert.match(answer(), /Day/)
    fields.set('day', { value: '2026-02-29' })
    assert.match(answer(), /YYYY/)
    fields.set('day', { value: '2028-02-29' })
    for (const value of ['-1', '3', '0x1', 'Infinity']) {
        fields.set('count', { value })
        assert.match(answer(), /Count/)
    }
    fields.set('count', { value: '0' })
    fields.set('location', { value: 'Elsewhere' })
    assert.match(answer(), /Location/)
    fields.set('location', { value: 'Elsewhere', other: true })
    assert.deepEqual(answerBody(answer()), { toolCallId: call, values: { day: '2028-02-29', count: '0',
        location: 'Elsewhere' }, otherFields: ['location'] })
})

test('handoff notes suppress only the server fallback and never open mismatched work', () => {
    const target = { run: randomUUID(), bot: thread.botId, thread: randomUUID() }
    const note = { childRunId: target.run, fromBotId: randomUUID(), fromBotName: 'Planner',
        toBotId: target.bot, delegationThreadId: target.thread, task: 'Review', outcome: 'done', answer: 'Yes' }
    const text = 'Planner asked: Review\nDone.\nAnswer: Yes'
    const project = handoff => history([message('assistant', [{ kind: 'handoff', handoff }, { kind: 'text', text }])])[0]
    assert.equal(project(note).text, '')
    assert.deepEqual(project(note).handoffs[0].target, target)
    assert.equal(project({ ...note, task: 'Different' }).text, text)
    assert.equal(project({ ...note, toBotId: randomUUID() }).handoffs, undefined)
    assert.equal(project({ ...note, delegationThreadId: '../other' }).text, text)
    const summary = { id: target.thread, botId: target.bot, isMain: false }
    const page = { summary, messages: [{ runId: target.run }] }
    assert.equal(checkWork(target, page), page)
    for (const wrong of [{ isMain: true }, { id: randomUUID() }, { botId: randomUUID() }])
        assert.throws(() => checkWork(target, { ...page, summary: { ...summary, ...wrong } }))
    assert.throws(() => checkWork(target, { ...page, messages: [{ runId }] }))
})

test('historical and live targets come from delegation events, never model arguments or a different run', () => {
    const target = { run: randomUUID(), bot: randomUUID(), thread: randomUUID() }
    const event = (seq, type, data) => ({ seq, runId, type, data: JSON.stringify({ toolCallId: call, ...data }) })
    const request = event(1, 'tool.requested', { toolName: 'message_bot', arguments: JSON.stringify({
        task: 'Review', bot_id: target.bot, childThreadId: randomUUID() }) })
    const start = event(2, 'delegation.started', { childRunId: target.run, childBotId: target.bot, childThreadId: target.thread })
    assert.deepEqual(readActivity([request, start], runId)[0].target, target)
    const live = liveRun()
    applyRunEvent(live, request, runId)
    assert.equal(activityOf(live).tools[0].handoff, undefined)
    assert.equal(applyRunEvent(live, { ...start, runId: target.run }, runId), 'cursor')
    applyRunEvent(live, { ...start, seq: 3 }, runId)
    assert.deepEqual(activityOf(live).tools[0].handoff.target, target)
    applyRunEvent(live, event(4, 'delegation.completed', { childRunId: target.run, childBotId: target.bot,
        outcome: 'completed', summary: 'Looks good' }), runId)
    assert.equal(activityOf(live).tools[0].handoff.answer, 'Looks good')
    applyRunEvent(live, event(5, 'tool.requested', { toolName: 'conversation.show', toolCallId: sibling }), runId)
    applyRunEvent(live, event(6, 'tool.completed', { toolCallId: sibling, outcome: 'completed', isError: false,
        preview: JSON.stringify(spec) }), runId)
    assert.equal(activityOf(live).tools[1].card.title, spec.title)
})

test('a lookup reads as a question to another bot with its answer, live and in history', () => {
    const target = { run: randomUUID(), bot: randomUUID(), thread: randomUUID() }
    const asked = JSON.stringify({ question: 'What is on today?', bot_id: target.bot })
    const said = result => history([
        message('assistant', [{ kind: 'tool_call', toolCallId: call, toolName: 'ask_bot_to_look_up', arguments: asked }]),
        message('tool', [{ kind: 'tool_result', toolCallId: call, result: JSON.stringify(result), isError: false }]),
    ])[0]
    const found = said({ note: 'Reference', source: { bot: 'Planner', tools_read: ['Calendar: List events'] }, answer: 'One meeting' })
    assert.deepEqual(found.tools, [])
    assert.deepEqual(found.handoffs, [{ task: 'What is on today?', outcome: 'done', bot: target.bot,
        answer: 'One meeting', source: { run: runId, call } }])
    assert.equal(said('No bot can look this up.').handoffs[0].answer, 'No bot can look this up.')
    const event = (seq, type, data) => ({ seq, runId, type, data: JSON.stringify({ toolCallId: call, ...data }) })
    const live = liveRun()
    applyRunEvent(live, event(1, 'tool.requested', { toolName: 'ask_bot_to_look_up', arguments: asked }), runId)
    applyRunEvent(live, event(2, 'delegation.started', { childRunId: target.run, childBotId: target.bot, childThreadId: target.thread }), runId)
    assert.deepEqual(activityOf(live).tools[0].handoff, { task: 'What is on today?', outcome: 'running',
        bot: target.bot, answer: undefined, target })
})

test('multi-step cards attach below the bot reply text instead of above it, stopping before a steering message', () => {
    const second = randomUUID()
    const rows = [
        message('assistant', [source(call)]),
        message('tool', [result(call)]),
        message('assistant', [{ kind: 'text', text: 'Pick what you want me to review:' }]),
    ]
    const messages = history(rows)
    assert.equal(messages[0].cards, undefined)
    assert.deepEqual(messages[0].tools, [])
    assert.equal(messages[2].cards?.length, 1)
    assert.equal(messages[2].cards[0].toolCallId, call)
    assert.equal(answerState(messages, messages[2], messages[2].cards[0], false), undefined)

    // With an intervening user message, Step 1's card stays before that message and is closed.
    const steered = history([
        message('assistant', [source(call)]),
        message('tool', [result(call)]),
        message('user', [{ kind: 'text', text: 'Actually switch topics' }], { authorUserId: principal }),
        message('assistant', [source(second)]),
        message('tool', [result(second)]),
        message('assistant', [{ kind: 'text', text: 'Updated options:' }]),
    ])
    assert.equal(steered[0].cards?.[0].toolCallId, call)
    assert.equal(answerState(steered, steered[0], steered[0].cards[0], false), 'Conversation moved on')
    assert.equal(steered[3].cards, undefined)
    assert.equal(steered[5].cards?.[0].toolCallId, second)
    assert.equal(answerState(steered, steered[5], steered[5].cards[0], false), undefined)
})

test('live cards stay under the reply and remain until history draws the stored card', () => {
    const card = { toolCallId: call, title: spec.title, content: parse(spec) }
    const tools = [{ toolCallId: call, card }]
    assert.deepEqual(liveCards(tools, [], []), [card])
    assert.equal(showLiveCards(runId, '', [card]), false)
    assert.equal(showLiveCards(runId, 'Here are the recordings.', [card]), true)
    assert.equal(showLiveCards(undefined, '', [card]), true)
    const stored = history([
        message('assistant', [source(call)]),
        message('tool', [result(call)]),
        message('assistant', [{ kind: 'text', text: 'Pick what you want me to review:' }]),
    ])
    assert.deepEqual(liveCards(tools, stored, []), [])
    assert.deepEqual(liveCards(tools, stored, stored[2].cards), stored[2].cards)
})

test('live deltas across distinct assistant message steps keep a paragraph break', () => {
    const live = liveRun()
    const firstId = randomUUID()
    const secondId = randomUUID()
    applyRunEvent(live, { seq: 1, runId, type: 'message.delta', data: JSON.stringify({ kind: 'text', messageId: firstId, text: 'Checking now.' }) }, runId)
    applyRunEvent(live, { seq: 2, runId, type: 'message.delta', data: JSON.stringify({ kind: 'text', messageId: secondId, text: 'Here are the results.' }) }, runId)
    assert.equal(activityOf(live).text, 'Checking now.\n\nHere are the results.')
})

test('a stored mention opens its bot by id and stays readable without a link after removal', () => {
    const bot = { id: randomUUID(), name: 'Scout 🌱', status: 'active' }
    const botMention = { botId: bot.id, botName: bot.name }
    const [m] = history([message('user', [{ kind: 'text', text: '🌻 Ask ' }, { kind: 'bot_mention', botMention }])])
    assert.equal(m.text, '🌻 Ask @Scout 🌱')
    const [mark] = m.skills
    assert.equal(mark.start, '🌻 Ask '.length)
    assert.equal(mentionedBot(mark, [bot]), bot)
    assert.equal(mentionedBot(mark, [{ ...bot, status: 'removed' }]), undefined)
    assert.equal(mentionedBot(mark, [{ ...bot, id: randomUUID() }]), undefined)
    const args = { task: m.text, bot_id: bot.id, message_id: m.id }
    const [row] = history([
        message('assistant', [{ kind: 'tool_call', toolName: 'message_bot', toolCallId: call, arguments: JSON.stringify(args) }]),
        message('tool', [{ kind: 'tool_result', toolCallId: call, result: JSON.stringify('Outcome: "done"\nAnswer: "Open."') }]),
    ])
    assert.equal(row.handoffs[0].answer, 'Open.')
    assert.equal(row.handoffs[0].bot, bot.id)
})

test('only a known helper’s approval enters the calling chat and leaves it on decision', () => {
    const live = liveRun()
    const child = randomUUID(), bot = randomUUID(), tool = randomUUID()
    let seq = 0
    const send = (run, type, data) => applyRunEvent(live, { seq: ++seq, runId: run, type, data: JSON.stringify(data) }, runId)
    send(runId, 'tool.requested', { toolCallId: call, toolName: 'message_bot', arguments: JSON.stringify({ task: 'Read', bot_id: bot }) })
    send(runId, 'delegation.started', { toolCallId: call, childRunId: child, childBotId: bot, childThreadId: randomUUID() })
    send(child, 'tool.requested', { toolCallId: tool, title: 'Read time', toolName: 'time_now' })
    assert.equal(send(child, 'message.delta', { kind: 'text', text: 'Private' }), 'cursor')
    assert.equal(send(randomUUID(), 'tool.approval_requested', { toolCallId: tool }), 'cursor')
    assert.equal(activityOf(live).tools.length, 1)
    assert.equal(send(child, 'tool.approval_requested', { toolCallId: tool }), 'view')
    assert.equal(activityOf(live).tools[1].helperId, bot)
    assert.equal(activityOf(live).tools[1].state, 'awaiting_approval')
    assert.equal(send(child, 'tool.approved', { toolCallId: tool }), 'view')
    assert.equal(activityOf(live).tools.length, 1)
    assert.equal(activityOf(live).text, '')
})

test('mention results show only answers and refusal reasons, never quoted model instructions', () => {
    const args = JSON.stringify({ task: 'Check', bot_id: randomUUID(), message_id: randomUUID() })
    for (const heading of ['[Request from a personal chat]', '[Handoff from another bot]']) {
        const reply = heading + '\nTask: "Check"\nOutcome: "failed"'
        assert.equal(outgoing(args, JSON.stringify(reply), 'failed').answer, undefined)
        const cut = outgoing(args, JSON.stringify(reply + '\nAnswer: "Partial" (cut at the stored limit)'), 'failed')
        assert.equal(cut.answer, 'Partial')
        assert.equal(cut.cut, true)
    }
    const refusal = '[Bot mention did not run]\nReason: "The bot is paused."'
    assert.equal(outgoing(args, JSON.stringify(refusal), 'failed').answer, 'The bot is paused.')
})
