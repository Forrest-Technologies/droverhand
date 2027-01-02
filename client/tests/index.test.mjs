import { test } from 'node:test'
import assert from 'node:assert/strict'
import { inbox } from '../src/chatIndex.ts'
const bots = [
    { id: '1', name: 'First', handle: 'first-bot' },
    { id: '2', name: 'Second', purpose: 'Plan tasks' },
]
const chats = [
    { id: 'a', botId: '1', lastActivityAt: '2026-01-01', isMain: true },
    {
        id: 'b',
        botId: '1',
        lastActivityAt: '2026-01-02',
        title: 'Review',
        attention: { waitingForYou: true },
        activeRunId: 'run',
    },
]
test('a main chat replaces its start row and recently used side chats stay reachable', () => {
    const rows = inbox(bots, chats, '')
    assert.deepEqual(
        rows.map((x) => x.title),
        ['Review', 'First', 'Second'],
    )
    assert.equal(rows[0].status, 'Approval')
    assert.equal(chats[0].id, 'a')
})
test('search matches title, bot name, handle and purpose without duplicate rows', () => {
    for (const [text, ids] of [
        ['reviEW', ['b']],
        ['First-bot', ['b', 'a']],
        ['tasks', ['2']],
        ['not found', []],
    ]) {
        assert.deepEqual(
            inbox(bots, chats, text).map((x) => x.id),
            ids,
        )
    }
})
test('an inaccessible bot does not hide an owned shared thread', () => {
    const row = inbox([], [{ ...chats[0], isShared: true }], '')[0]
    assert.equal(row.status, 'Shared')
    assert.equal(row.bot, undefined)
})

import { empty, encode, decode, canSend } from '../src/parts.ts'
test('a file-only message can send and its draft survives a restart', () => {
    const parts = {
        files: [{ id: '123', name: 'test file', size: 54 }],
        quote: { id: '456', text: 'Selected' },
    }
    assert.equal(canSend(' ', parts), true)
    assert.deepEqual(decode(encode(parts)), parts)
    assert.equal(encode(empty), '')
    assert.deepEqual(decode(null), empty)
})
test('a quote alone is not a message and malformed attachments fail closed', () => {
    assert.equal(canSend('\n', { files: [], quote: { id: '456', text: 'Selected' } }), false)
    assert.throws(() => decode('{"files":[{"name":"file"}]}'))
})

import { crewTree, managers, patch } from '../src/crewTree.ts'
test('crew is ordered with parents first and no move underneath oneself', () => {
    const crew = [
        { id: 'leaf', parentBotId: 'child' },
        { id: 'top' },
        { id: 'child', parentBotId: 'top' },
        { id: 'other' },
    ]
    assert.deepEqual(
        crewTree(crew).map(({ bot, depth }) => [bot.id, depth]),
        [
            ['top', 0],
            ['child', 1],
            ['leaf', 2],
            ['other', 0],
        ],
    )
    assert.deepEqual(
        managers(crew, 'child').map((x) => x.id),
        ['top', 'other'],
    )
})
test('missing parents and cyclic input never lose or duplicate a bot', () => {
    const crew = [
        { id: 'one', parentBotId: 'two' },
        { id: 'two', parentBotId: 'one' },
        { id: 'three', parentBotId: 'missing' },
    ]
    assert.equal(new Set(crewTree(crew).map((x) => x.bot.id)).size, 3)
    assert.equal(managers(crew, 'one').length, 1)
})
test('editing name preserves instructions, description and approvals unless explicitly changed', () => {
    const bot = { name: 'Old', instructions: 'Run', descriptionForBots: 'Brief', approvalLevel: 'space' }
    assert.deepEqual(patch(bot, ' New ', 'Brief', 'Run', 'space'), { name: 'New' })
    assert.deepEqual(patch(bot, 'Old', '', 'Run', 'space'), { description: '' })
})

import { ordered, recover } from '../src/outbox.ts'
test('reopening waits for acceptance and clearing only in the same thread', async () => {
    const seen = []
    let finish
    const sent = new Promise((resolve) => {
        finish = resolve
    })
    const send = ordered('a', async () => {
        await sent
        seen.push('accepted')
    })
    const reopen = ordered('a', async () => seen.push('restored'))
    await ordered('b', async () => seen.push('unrelated'))
    assert.deepEqual(seen, ['unrelated'])
    finish()
    await Promise.all([send, reopen])
    assert.deepEqual(seen, ['unrelated', 'accepted', 'restored'])
})
test('a failed write cannot poison the next read or discard new input', async () => {
    const first = ordered('c', async () => {
        throw new Error('offline')
    })
    const next = ordered('c', async () => 42)
    await assert.rejects(first, /offline/)
    assert.equal(await next, 42)
    assert.equal(recover('old', 'new'), 'old\nnew')
    assert.equal(recover('old', ''), 'old')
    assert.equal(recover('', 'new'), 'new')
})

import { actions } from '../src/messageActions.ts'
const question = { id: '1', role: 'user', owned: true, text: 'question', tools: [], pending: false }
const reply = {
    id: '2',
    role: 'assistant',
    owned: true,
    text: 'answer',
    tools: [],
    pending: false,
    runId: 'r',
    versions: ['a', '2', 'z'],
}
test('version changes respect order, ownership and a live run', () => {
    const messages = [question, reply]
    const view = actions(reply, messages)
    assert.equal(view.previous, 'a')
    assert.equal(view.next, 'z')
    assert.equal(view.regenerate, true)
    assert.equal(actions({ ...reply, scheduled: true }, messages).regenerate, false, 'a routine’s report answers no message')
    assert.equal(actions({ ...reply, owned: false }, messages).rewrite, false)
    assert.equal(actions(reply, messages, 'busy').next, undefined)
    assert.equal(actions(reply, messages, 'busy').regenerate, false)
    assert.equal(actions(question, messages).resend, true)
    assert.equal(actions(reply, [...messages, { ...reply, id: 'later' }]).rewrite, false)
})
test('queued messages can only steer their own named run', () => {
    const queued = { ...question, pending: true, steerableRunId: 'r' }
    const view = actions(queued, [queued], 'r')
    assert.equal(view.rewrite, true)
    assert.equal(view.steer, true)
    assert.equal(view.react, false)
    for (const change of [
        { owned: false },
        { scheduled: true },
        { steers: true },
        { withheld: true },
        { steerableRunId: 'another' },
    ]) {
        assert.equal(actions({ ...queued, ...change }, [queued], 'r').steer, false)
    }
})

import { projectBoardOpen, projectChanges, projectLanding, bytes } from '../src/project.ts'
test('project edits preserve omitted fields and distinguish clearing from omission', () => {
    const before = {
        name: 'Desk',
        description: 'Work',
        instructions: 'Check drafts',
        botIds: ['other', 'mine'],
    }
    assert.deepEqual(
        projectChanges(before, { ...before, name: ' Desk ', botIds: ['mine', 'other'] }),
        {},
    )
    assert.deepEqual(projectChanges(before, { ...before, instructions: '' }), { instructions: '' })
    assert.deepEqual(projectChanges(before, { ...before, botIds: [] }), { botIds: [] })
    assert.deepEqual(projectChanges(before, { ...before, knowledgeBaseId: null }), {})
    assert.deepEqual(projectChanges(before, { ...before, knowledgeBaseId: 'office' }), { knowledgeBaseId: 'office' })
    assert.deepEqual(projectChanges({ ...before, knowledgeBaseId: 'office' }, { ...before, knowledgeBaseId: null }),
        { knowledgeBaseId: null })
    assert.equal(bytes(1), '1 byte')
    assert.equal(bytes(2048), '2.0 KB')
})

test('project landing follows boards, cards, and chats', () => {
    const open = { boardsAllowed: true, boardEnabled: null }
    assert.equal(projectBoardOpen(open), true)
    assert.equal(projectBoardOpen({ boardsAllowed: true, boardEnabled: false }), false)
    assert.equal(projectBoardOpen({ boardsAllowed: false, boardEnabled: true }), false)
    assert.equal(projectLanding(open, 1, 0), 'Board')
    assert.equal(projectLanding(open, 0, 2), 'Chats')
    assert.equal(projectLanding(open, 0, 0), 'Board')
    assert.equal(projectLanding({ boardsAllowed: false }, 0, 1), 'Chats')
    assert.equal(projectLanding({ boardsAllowed: true, boardEnabled: false }, 3, 1), 'Chats')
})

import { activityTime } from '../src/chatIndex.ts'
test('inbox times refer to the device calendar day and handle absent metadata', () => {
    const now = new Date(2026, 11, 18, 11, 32)
    assert.equal(
        activityTime(now.toISOString(), now),
        now.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true }),
    )
    assert.equal(activityTime('invalid', now), '')
    assert.match(activityTime(new Date(2025, 0, 1).toISOString(), now), /2025/)
})

import { supported } from '../src/catalog.ts'
import { findModels, modelChoices } from '../src/modelChoice.ts'
test('catalog uses server capabilities and finds display names, identifiers and voice support', () => {
    const model = {
        displayName: 'Desk',
        model: 'a/one',
        capabilities: { vision: false, realtimeVoice: true },
    }
    assert.deepEqual(supported(model), ['Live voice'])
    const found = query => findModels(modelChoices([model]), query).map(row => row.model)
    for (const query of ['desk', 'a/one', '  VOICE  '])
        assert.deepEqual(found(query), [model.model])
    assert.deepEqual(found('Images'), [])
})

import { botModelChange } from '../src/crewTree.ts'
test('editing bot details does not resend the model unless its identifier or connection changed', () => {
    const original = { modelConnectionId: 'first', model: 'small' }
    assert.deepEqual(botModelChange(original, 'first', ' small '), {})
    assert.deepEqual(botModelChange(original, 'second', 'small'), {
        connection: 'second',
        model: 'small',
    })
    assert.deepEqual(botModelChange(original, 'first', ' large '), {
        connection: 'first',
        model: 'large',
    })
})

import { sequence, sample } from '../src/poses.ts'
test('sprite timing follows the server and rejects cells outside the sheet', () => {
    const frames = [
        { frame: 1, milliseconds: 100, x: 0 },
        { frame: 3, milliseconds: 100, x: 0.2 },
    ]
    const sheet = {
        states: { Rest: [frames[0]], Thinking: frames, Tool: [{ frame: 4, milliseconds: 30 }] },
    }
    assert.equal(sequence(sheet, 'Thinking', 2, 2).loop, true)
    assert.equal(sequence(sheet, 'Rest', 2, 2).loop, false)
    assert.equal(sequence(sheet, 'Tool', 2, 2).frames[0].frame, 1)
    assert.equal(sequence(sheet, 'Listening', 1, 1), null)
    assert.equal(sample(frames, 100, true).frame, 3)
    assert.equal(sample(frames, 200, true).frame, 1)
    assert.equal(sample(frames, 200, false).frame, 3)
    assert.ok(Math.abs(sample(frames, 50, true).x - 0.1) < 0.001)
})

import { botPreferences } from '../src/crewTree.ts'
test('symbol and behavior edits preserve uploaded pictures, sheets, and unrelated rules', () => {
    const before = {
        acceptsBotRequests: true,
        initiativeAllowed: true,
        suggestRules: true,
        ignoresSpaceInstructions: false,
        emoji: '🌿',
    }
    assert.deepEqual(
        botPreferences(before, { initiativeAllowed: false, acceptsBotRequests: true }, '🌿'),
        { initiativeAllowed: false },
    )
    assert.deepEqual(botPreferences(before, {}, ''), { symbol: '' })
    assert.deepEqual(botPreferences({ ...before, fileId: 'file' }, {}, '⭐'), {})
    assert.deepEqual(botPreferences({ ...before, sheetFileId: 'sheet' }, {}, '⭐'), {})
})
test('branch only through stored visible turns, never an unfinished reply', () => {
    const turns = [question, reply]
    assert.equal(actions(reply, turns).fork, true)
    assert.equal(actions(question, turns, 'r').fork, true)
    assert.equal(actions(reply, turns, 'r').fork, false)
    for (const changed of [{ withheld: true }, { pending: true }, { role: 'tool' }, { id: 'removed' }]) {
        assert.equal(actions({ ...reply, ...changed }, turns).fork, false)
    }
    const pending = { ...question, id: 'q', pending: true }
    const choice = actions(reply, [...turns, pending])
    assert.equal(choice.regenerate, false)
    assert.equal(choice.rewrite, false)
    assert.equal(choice.next, undefined)
})
test('only owned removable turns show delete and the server decides when undo expires', async () => {
    const { undoOffer } = await import('../src/messageActions.ts')
    const turns = [question, reply]
    assert.equal(actions(reply, turns).remove, true)
    assert.equal(actions(reply, turns, 'r').remove, false)
    assert.equal(actions({ ...question, pending: true }, turns, 'r').remove, true)
    assert.equal(actions({ ...question, owned: false }, turns).remove, false)
    assert.equal(actions({ ...reply, withheld: true }, turns).remove, false)
    const replyGone = { ids: ['2'], undoUntil: '2026-12-18T03:01:00Z' }
    const until = Date.parse(replyGone.undoUntil)
    assert.deepEqual(undoOffer('2', replyGone, until - 1), { message: '2', until })
    assert.equal(undoOffer('2', replyGone, until), undefined)
    assert.equal(undoOffer('2', { ids: ['2'] }, 0), undefined)
    assert.equal(undoOffer('other', replyGone, 0), undefined)
})
test('only inactive private side chats offer removal and approval wins over activity', async () => {
    const { removable, stateOf } = await import('../src/chatIndex.ts')
    const t = { isMain: false, isShared: false }
    assert.equal(removable(t), true)
    for (const change of [{ isMain: true }, { isShared: true }, { activeRunId: 'working' }])
        assert.equal(removable({ ...t, ...change }), false)
    assert.equal(stateOf({ ...t, attention: { waitingForYou: true }, activeRunId: 'r' }), 'Approval')
})
test('memory edits reject empty and unchanged input, exchanged files retain message identity', async () => {
    const { changeNote, exchangeKey } = await import('../src/records.ts')
    const note = { id: 'a', text: 'Keep' }
    assert.equal(changeNote(note, '  Keep '), undefined)
    assert.equal(changeNote(null, '\n'), undefined)
    assert.equal(changeNote(null, ' Keep ').action, 'addNote')
    assert.deepEqual(changeNote(note, ' New '), { action: 'changeNote', text: 'New', note: 'a' })
    const file = { threadId: 'a', messageId: 'b', file: { id: 'c' } }
    assert.notEqual(exchangeKey(file), exchangeKey({ ...file, messageId: 'd' }))
})
test('memory is an explicit bot-wide edit and does not write unrelated settings', async () => {
    const { botPreferences } = await import('../src/crewTree.ts')
    const bot = { memoryEnabled: false, emoji: '🌿', initiativeAllowed: true }
    assert.deepEqual(botPreferences(bot, { memoryEnabled: true }, '🌿'), { memoryEnabled: true })
    assert.deepEqual(botPreferences(bot, { memoryEnabled: false }, '🌿'), {})
})
test('built-in characters have stable artwork for each active state', async () => {
    const { characterIndex } = await import('../src/poses.ts')
    const { default: art } = await import('../assets/characters.json', { with: { type: 'json' } })
    assert.equal(art.length, 3)
    for (let i = 0; i < 3; i++) {
        assert.equal(characterIndex(String(i).padStart(6, '0') + '-id'), i)
        const states = [
            'Rest',
            'Thinking',
            'Writing',
            'Tool',
            'Waiting',
            'Failed',
            'Listening',
            'Talking',
            'Full',
        ]
        const pictures = states.map((state) => art[i][state])
        assert(pictures.every((value) => value.startsWith('data:image/png;base64,')))
        assert.equal(new Set(pictures).size, pictures.length)
    }
})
test('a profile can replace a live bot’s still picture and preserves saved animations', async () => {
    const { portraitEdit } = await import('../src/crewTree.ts')
    const photo = { fileId: 'previous' }
    assert.deepEqual(portraitEdit(photo, undefined, ''), {})
    assert.deepEqual(portraitEdit(photo, null, ''), { previousFile: 'previous', symbol: '' })
    assert.deepEqual(portraitEdit(photo, null, ' 🌿 '), { previousFile: 'previous', symbol: '🌿' })
    assert.deepEqual(portraitEdit(photo, 'new', ''), { previousFile: 'previous', portrait: 'new' })
    assert.deepEqual(portraitEdit({ ...photo, liveFace: true }, 'new', ''), { previousFile: 'previous', portrait: 'new' })
    assert.deepEqual(portraitEdit({ ...photo, sheetFileId: 'sprite' }, null, ''), {})
})

import { canCopy } from '../src/messageActions.ts'
test('copy and quote only offer eligible visible chat text', () => {
    assert.ok(canCopy(question))
    assert.ok(canCopy({ ...reply, owned: false }))
    for (const change of [
        { text: ' ' },
        { pending: true },
        { withheld: true },
        { role: 'tool' },
        { role: 'system' },
    ]) {
        assert.equal(canCopy({ ...reply, ...change }), false)
    }
})

import { quoteDraft, quoteTarget } from '../src/messageActions.ts'
test('a quote uses the bounded contract excerpt including file-only posts, never pending or withheld content', () => {
    const file = { id: 'sent', role: 'user', text: '', excerpt: 'Field notes.txt' }
    assert.deepEqual(quoteDraft(file), { id: 'sent', text: file.excerpt })
    assert.deepEqual(quoteDraft({ ...file, role: 'assistant', text: 'full text', excerpt: 'preview' }), {
        id: 'sent',
        text: 'preview',
    })
    for (const flags of [{ withheld: true }, { pending: true }, { role: 'tool' }, { excerpt: ' ' }])
        assert.equal(quoteDraft({ ...file, ...flags }), undefined)
})
test('quoted source navigation requires a current, readable target and never silently substitutes an edit', () => {
    const current = { id: 'last', versions: ['first', 'last'] }
    assert.equal(quoteTarget([current], 'last'), 'current')
    assert.equal(quoteTarget([current], 'first'), 'earlier')
    assert.equal(quoteTarget([current], 'other'), 'missing')
    assert.equal(quoteTarget([{ id: 'last', withheld: true }], 'last'), 'missing')
    assert.equal(quoteTarget([{ id: 'last', pending: true }], 'last'), 'missing')
})

import { chatSections } from '../src/chatIndex.ts'
import { charactersFor } from '../src/poses.ts'
test('waiting, failed and unread chats precede the crew without duplicating the same conversation', () => {
    const tree = [
        { bot: bots[0], depth: 0 },
        { bot: { ...bots[1], parentBotId: '1', status: 'paused' }, depth: 1 },
    ]
    const threads = [
        ...chats,
        { ...chats[1], id: 'c', attention: { hasNew: true } },
        { ...chats[1], id: 'd', attention: { failed: true } },
        { ...chats[1], id: 'e', attention: undefined, activeRunId: undefined },
        { ...chats[1], id: 'f', attention: undefined },
    ]
    const rows = chatSections(
        inbox(
            tree.map((item) => item.bot),
            threads,
            '',
        ),
        tree,
    )
    assert.deepEqual(
        rows.map((r) => r.id),
        ['b', 'd', 'c', 'f', 'a', '2', 'e'],
    )
    assert.equal(rows[0].statusText, 'Waiting for you')
    assert.equal(rows[3].statusText, 'Working')
    assert.equal(rows[5].detailText, 'Reports to First')
    assert.equal(rows[5].statusText, 'Paused')
    assert.equal(rows[5].depth, 1)
    assert.equal(rows.at(-1).heading, 'Side chats')
    const match = inbox(
        tree.map((item) => item.bot),
        threads,
        'tasks',
    )
    assert.equal(match[0].detail, 'Plan tasks')
})
test('crew portraits distribute collisions and stay assigned across sorting or filtering the display', () => {
    const crew = ['02', '03', '01'].map((n) => ({ id: '001abc-0000-' + n }))
    const slots = charactersFor(crew)
    assert.equal(new Set(slots.values()).size, 3)
    assert.deepEqual(charactersFor(crew.reverse()), slots)
    const more = charactersFor([...crew, { id: '001abc-0000-04' }])
    for (const [key, slot] of slots) assert.equal(more.get(key), slot)
})

import { acceptsBot, projectChatBots } from '../src/project.ts'
test('projects with no assignments allow every active bot, paused bots keep their history only', () => {
    const crew = [
        { id: 'one', status: 'active' },
        { id: 'two', status: 'paused' },
        { id: 'three', status: 'active' },
    ]
    for (const project of [{}, { botIds: [] }]) {
        assert.deepEqual(projectChatBots(project, crew), [crew[0], crew[2]])
    }
    const restricted = { botIds: ['two', 'three'] }
    assert.ok(!acceptsBot(restricted, 'one'))
    assert.ok(acceptsBot(restricted, 'two'))
    assert.deepEqual(projectChatBots(restricted, crew), [crew[2]])
    assert.deepEqual(projectChatBots({ botIds: ['missing'] }, crew), [])
})

import { modelLimits } from '../src/crewTree.ts'
test('model limits round trip zero and decimal commas without touching unedited choices', () => {
    const saved = { temperature: 0.8, maxOutputTokens: 150 }
    assert.deepEqual(modelLimits(saved, { temperature: '0,80', maxOutputTokens: '150' }).patch, {})
    assert.deepEqual(modelLimits(saved, { temperature: '0' }).patch, {
        limits: { temperature: 0 },
        previousLimits: { temperature: 0.8 },
    })
    assert.deepEqual(modelLimits(saved, { maxOutputTokens: '' }).patch, {
        limits: { maxOutputTokens: null },
        previousLimits: { maxOutputTokens: 150 },
    })
    assert.deepEqual(modelLimits({}, { temperature: '2', maxOutputTokens: '1000000' }).patch, {
        limits: { temperature: 2, maxOutputTokens: 1000000 },
        previousLimits: { temperature: null, maxOutputTokens: null },
    })
    for (const temperature of ['two', '-0.2', 'NaN', '2.1', '0x01', '1..3'])
        assert.ok(modelLimits(saved, { temperature }).problem)
    for (const maxOutputTokens of ['0', '1.5', '-1', '1000001', 'Infinity', '1e3'])
        assert.ok(modelLimits(saved, { maxOutputTokens }).problem)
})

import { editHandle } from '../src/crewTree.ts'
test('changing a handle is explicit, bounded and reversible before Save', () => {
    assert.deepEqual(editHandle('desk', ' desk ').patch, {})
    assert.deepEqual(editHandle('desk', 'desk-2').patch, { handle: 'desk-2' })
    for (const handle of ['t', '1', 'r--2', 'a'.repeat(100)])
        assert.equal(editHandle('desk', handle).invalid, false)
    for (const handle of ['', '-left', 'end-', 'CAPS', 'a b', 'a'.repeat(101)])
        assert.ok(editHandle('desk', handle).invalid)
})

import { crewRows } from '../src/crewTree.ts'
test('wide Crew only pairs adjacent leaf siblings and keeps reports with their own lead', () => {
    const bots = [
        { id: 'a' },
        { id: 'b', parentBotId: 'a' },
        { id: 'c', parentBotId: 'a' },
        { id: 'd', parentBotId: 'a' },
        { id: 'e', parentBotId: 'd' },
        { id: 'f', parentBotId: 'd' },
        { id: 'g', parentBotId: 'a' },
        { id: 'h' },
        { id: 'i', parentBotId: 'h' },
    ]
    const layout = (wide) => crewRows(bots, wide).map((row) => row.map(({ bot }) => bot.id).join(''))
    assert.deepEqual(
        layout(false),
        bots.map((v) => v.id),
    )
    assert.deepEqual(layout(true), ['a', 'bc', 'd', 'ef', 'g', 'h', 'i'])
    assert.deepEqual(
        crewRows(bots, true)
            .flat()
            .map((i) => i.count),
        [4, 0, 0, 2, 0, 0, 0, 1, 0],
    )
})
