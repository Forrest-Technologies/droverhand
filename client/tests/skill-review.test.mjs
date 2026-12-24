import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport } from '../src/actions.ts'
import { findSections, sections } from '../src/editorSections.ts'
import { memoryEditsFrom, projectMemory } from '../src/botMemory.ts'
import { readBotDetail, updateRequest, validateDefinition } from '../src/botDefinition.ts'
import { outcome, placeFixes } from '../src/skillProposals.ts'

const space = '99999999-9999-4999-8999-999999999999'
const thread = '77777777-7777-4777-8777-777777777777'
const id = '55555555-5555-4555-8555-555555555555'
const scope = { account: 'owner@example.com', space }
const root = `/api/spaces/${space}`
const values = { name: 'export-report', description: 'Exports the report.', steps: '1. Open it.' }
const fix = {
    id, kind: 'change', status: 'waiting', line: 'Scout has a fix for export-report: the address moved.',
    skillId: '44444444-4444-4444-8444-444444444444', values: { ...values, steps: '1. Open the new address.' }, before: values,
    messageIds: ['m2'], canDecide: true, canUndo: false, createdAt: '2026-12-22T10:20:00Z',
}

function problem(status, title) {
    return Response.json({ status, title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(routes) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const requested = new URL(url).pathname
            if (requested === '/api/antiforgery') return Response.json({})
            if (requested === '/api/sign-in') return Response.json({
                userId: 'owner', email: 'owner@example.com', displayName: 'Owner',
                spaces: [{ id: space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' }],
            })
            const key = `${init.method} ${requested}`
            calls.push(init.body === undefined ? [key] : [key, JSON.parse(init.body)])
            return routes[key]()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('a conversation’s proposals are read, answered and undone', async () => {
    const { request, calls } = await signedIn({
        [`GET ${root}/threads/${thread}/skill-proposals`]: () => Response.json({ proposals: [fix] }),
        [`POST ${root}/skill-proposals/${id}/decision`]: () => Response.json({ ...fix, status: 'applied', canUndo: true }),
        [`POST ${root}/skill-proposals/${id}/undo`]: () => Response.json({ ...fix, status: 'undone' }),
    })
    assert.deepEqual(await request('skillFixes', { ...scope, thread }), [fix])
    const applied = await request('answerSkillFix', { ...scope, fix: id, approved: true, ...fix.values })
    assert.deepEqual([applied.status, applied.canUndo], ['applied', true])
    await request('answerSkillFix', { ...scope, fix: id, approved: false })
    assert.equal((await request('undoSkillFix', { ...scope, fix: id })).status, 'undone')
    assert.deepEqual(calls.slice(1), [
        [`POST ${root}/skill-proposals/${id}/decision`, { approved: true, ...fix.values }],
        [`POST ${root}/skill-proposals/${id}/decision`, { approved: false }],
        [`POST ${root}/skill-proposals/${id}/undo`],
    ])
})

test('a problem has no words to save, and a change must have them', async () => {
    let row = { ...fix, kind: 'problem', values: null, before: null }
    const { request } = await signedIn({
        [`GET ${root}/threads/${thread}/skill-proposals`]: () => Response.json({ proposals: [row] }),
    })
    assert.equal((await request('skillFixes', { ...scope, thread }))[0].values, null)
    row = { ...fix, values: null }
    await assert.rejects(request('skillFixes', { ...scope, thread }), { message: 'The server’s skills could not be read.' })
})

test('a refusal keeps the server’s sentence', async () => {
    let answer
    const { request } = await signedIn({
        [`GET ${root}/threads/${thread}/skill-proposals`]: () => answer(),
        [`POST ${root}/skill-proposals/${id}/decision`]: () => answer(),
        [`POST ${root}/skill-proposals/${id}/undo`]: () => answer(),
    })
    const undo = () => request('undoSkillFix', { ...scope, fix: id })
    for (const title of [
        'This skill was edited after the change. Undoing would lose that edit.',
        'A change can be undone for 7 days, and this one is older.',
        'This change was already undone.',
    ]) {
        answer = () => problem(409, title)
        await assert.rejects(undo, { status: 409, message: title })
    }
    answer = () => { throw new TypeError('offline') }
    await assert.rejects(undo, { message: 'Couldn’t confirm the undo. Try again.' })
    await assert.rejects(request('skillFixes', { ...scope, thread }), { message: 'Couldn’t check for skill fixes. Try again.' })
    answer = () => problem(404, 'Not found')
    await assert.rejects(request('skillFixes', { ...scope, thread }), { status: 404 })
})

test('each state has its words', () => {
    const words = (status, kind = 'change') => outcome({ ...fix, status, kind })
    assert.equal(words('waiting'), undefined)
    assert.equal(words('applied'), 'Skill changed')
    assert.equal(words('applied', 'new'), 'Skill saved')
    assert.equal(words('undone'), 'Change undone')
    assert.equal(words('discarded'), 'Discarded')
    assert.equal(words('closed'), 'The skill or the bot changed since, so this proposal is closed.')
    assert.equal(words('closed', 'new'), 'The bot changed since, so this proposal is closed.')
})

const row = (name, time) => ({ id: name, createdAt: `2026-12-22T${time}:00Z` })
const rows = [row('m1', '10:00'), row('m2', '10:05'), row('m3', '11:00')]
const placed = ({ after, end }) => ({ after: [...after].map(([at, fixes]) => [at, fixes.length]), end: end.length })

test('a proposal stands below the last message that came before it', () => {
    assert.deepEqual(placed(placeFixes([fix, { ...fix, id: 'b' }], rows, true)), { after: [['m2', 2]], end: 0 })
    assert.deepEqual(placed(placeFixes([{ ...fix, createdAt: '2026-12-22T12:00:00Z' }], rows, true)), { after: [['m3', 1]], end: 0 })
})

test('one that waits is always reachable on the newest page, and a settled one keeps its place in the past', () => {
    const past = { ...fix, createdAt: '2026-12-21T10:00:00Z' }
    assert.deepEqual(placed(placeFixes([past, { ...past, status: 'applied' }], rows, true)), { after: [], end: 1 })
    assert.deepEqual(placed(placeFixes([past], rows, false)), { after: [], end: 0 })
})

test('an earlier page shows a proposal only where it can tell the place', () => {
    const later = { ...fix, createdAt: '2026-12-22T12:00:00Z', messageIds: ['elsewhere'] }
    assert.deepEqual(placed(placeFixes([later], rows, false)), { after: [], end: 0 })
    assert.deepEqual(placed(placeFixes([{ ...later, messageIds: ['m1'] }], rows, false)), { after: [['m3', 1]], end: 0 })
    assert.deepEqual(placed(placeFixes([fix], rows, false)), { after: [['m2', 1]], end: 0 })
})

const bot = memorySettings => readBotDetail({
    id, name: 'Scout', handle: 'scout', handleChosen: false, descriptionForBots: '', instructions: 'Be brief.',
    avatar: { emoji: null, fileId: null, sheetFileId: null, sheet: null, liveFace: false },
    modelConnectionId: space, model: 'sample-model',
    modelSettings: { temperature: null, maxOutputTokens: null, reasoningEffort: null, webSearch: 'off',
        structuredOutput: false, fallbacks: [], useSpaceFallbacks: false },
    memorySettings: { enabled: false, compaction: 'summarization', compactAtTokens: null, compactAtPercent: null,
        keepRecentMessages: null, maxNoteCharacters: null, maxNotesCharacters: null, ...memorySettings },
    sandboxPolicy: 'none', sandboxSharedWith: [], sandboxSettings: { network: 'off', allowedHosts: [], idleTimeoutMinutes: null,
        desktop: false, screenReader: null, size: 'standard', cpu: null, memoryMb: null },
    status: 'active', parentBotId: null, depth: 0, buildLimits: { maxChildren: null, maxDepthBelow: null },
    runLimits: { maxSteps: null, maxTokens: null, maxDelegations: null, maxJudgedChecks: null },
    createdByUserId: null, createdByBotId: null, acceptsBotRequests: true, suggestRules: true, initiativeAllowed: true,
    voice: null, ignoresSpaceInstructions: false, approvalLevel: 'space', simliFaceId: null, talkingAvatarId: null,
})

test('the two review settings follow the default, and only a server that has them shows them', () => {
    const { skillReviewMinutes, skillReviewTurns } = projectMemory(bot({ skillReviewMinutes: 30, skillReviewTurns: null }))
    assert.deepEqual([skillReviewMinutes.text, skillReviewMinutes.shown], ['30', true])
    assert.deepEqual([skillReviewTurns.text, skillReviewTurns.shown], ['', true])
    assert.equal(projectMemory(bot({})).skillReviewMinutes.shown, false)
    const saved = bot({ skillReviewMinutes: 30, skillReviewTurns: 4 })
    const { memorySettings } = updateRequest(saved, memoryEditsFrom({ skillReviewMinutes: '15', skillReviewTurns: '' }))
    assert.deepEqual([memorySettings.skillReviewMinutes, memorySettings.skillReviewTurns], [15, null])
    // An edit of something else leaves them alone, and an older server is not sent what it does not know.
    assert.equal(updateRequest(saved, memoryEditsFrom({ maxNoteCharacters: '50' })).memorySettings.skillReviewMinutes, 30)
    assert.ok(!('skillReviewMinutes' in updateRequest(bot({}), memoryEditsFrom({ maxNoteCharacters: '50' })).memorySettings))
})

test('a setting outside its range is refused with the server’s sentence before it is sent', () => {
    const saved = bot({ skillReviewMinutes: null, skillReviewTurns: null })
    const check = edit => validateDefinition(saved, memoryEditsFrom(edit))
    for (const skillReviewMinutes of ['0', '1441', '1.5', 'x'])
        assert.equal(check({ skillReviewMinutes }), 'Choose from 1 minute to 1,440 minutes of quiet before a skill review.')
    for (const skillReviewTurns of ['0', '201'])
        assert.equal(check({ skillReviewTurns }), 'Choose from 1 to 200 messages before a skill review.')
    assert.equal(check({ skillReviewMinutes: '1440', skillReviewTurns: '200' }), null)
})

test('the settings are found under Memory and initiative', () => {
    assert.equal(sections.behavior[0], 'Memory and initiative')
    const summaries = Object.fromEntries(Object.keys(sections).map(key => [key, '']))
    assert.ok(findSections('skill review', summaries).includes('behavior'))
})
