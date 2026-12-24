import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { toolGroups } from '../src/messageReading.ts'
import { cannotSave, cardWords, fieldLabels, proposesSkill, referenceLine } from '../src/skillProposals.ts'
import { skillNeeds } from '../src/skills.ts'
import { projectHistory } from '../src/view.ts'

const space = '99999999-9999-4999-8999-999999999999'
const call = '55555555-5555-4555-8555-555555555555'
const skill = '44444444-4444-4444-8444-444444444444'
const scope = { account: 'owner@example.com', space }
const route = `/api/spaces/${space}/tool-calls/${call}`
const values = { name: 'export-report', description: 'Exports the report.', steps: '1. Open it.\n2. Export it.' }
const waiting = { toolCallId: call, kind: 'new', state: 'waiting', canSave: true, skillId: null, values, before: null }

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

test('a proposal is read whole, and what is saved is what the person left', async () => {
    const edited = { ...values, steps: values.steps + '\n3. Send it.' }
    const { request, calls } = await signedIn({
        [`GET ${route}/skill-proposal`]: () => Response.json(waiting),
        [`POST ${route}/skill-decision`]: () => Response.json({ ...waiting, state: 'saved', canSave: false, skillId: skill, values: edited }),
    })
    assert.ok(implementedActions.includes('answerSkillProposal'))
    assert.deepEqual(await request('skillProposal', { ...scope, call }), waiting)
    const saved = await request('answerSkillProposal', { ...scope, call, approved: true, ...edited })
    assert.deepEqual([saved.state, saved.skillId, saved.values], ['saved', skill, edited])
    assert.deepEqual(calls.at(-1), [`POST ${route}/skill-decision`, { approved: true, ...edited }])
})

test('a decline sends no words', async () => {
    const { request, calls } = await signedIn({
        [`POST ${route}/skill-decision`]: () => Response.json({ ...waiting, state: 'declined', canSave: false }),
    })
    const answer = await request('answerSkillProposal', { ...scope, call, approved: false, ...values })
    assert.equal(answer.state, 'declined')
    assert.deepEqual(calls.at(-1), [`POST ${route}/skill-decision`, { approved: false }])
    await assert.rejects(request('answerSkillProposal', { ...scope, call }), /Choose whether/)
    await assert.rejects(request('answerSkillProposal', { ...scope, call: '../x', approved: false }), /no longer available/)
    assert.equal(calls.length, 1)
})

test('a refusal keeps the server’s sentence', async () => {
    let answer
    const { request } = await signedIn({
        [`POST ${route}/skill-decision`]: () => answer(),
        [`GET ${route}/skill-proposal`]: () => answer(),
    })
    const save = () => request('answerSkillProposal', { ...scope, call, approved: true, ...values })
    for (const [status, title] of [
        [400, 'A skill can have up to 20,000 characters.'],
        [409, 'Another skill is already named export-report.'],
        [409, 'This call is no longer waiting for an answer.'],
        [409, 'Bots cannot propose skills in this space now.'],
        [409, 'This skill is no longer in the library, so it cannot be changed.'],
    ]) {
        answer = () => problem(status, title)
        await assert.rejects(save, { status, message: title })
    }
    answer = () => problem(403, 'Forbidden')
    await assert.rejects(save, { message: 'Only an owner or admin can change skills.' })
    answer = () => { throw new TypeError('offline') }
    await assert.rejects(save, { message: 'Couldn’t confirm the answer. Try again.' })
    await assert.rejects(request('skillProposal', { ...scope, call }), { message: 'Couldn’t load the proposed skill. Try again.' })
    answer = () => problem(404, 'Not found')
    await assert.rejects(request('skillProposal', { ...scope, call }), { status: 404, message: 'This proposal is no longer available.' })
    answer = () => Response.json({ ...waiting, state: 'odd' })
    await assert.rejects(request('skillProposal', { ...scope, call }), { message: 'The server’s skills could not be read.' })
})

test('the card says what saving does and names the first missing field', () => {
    assert.deepEqual(cardWords('new'), { title: 'Save this as a skill?', save: 'Save skill' })
    assert.deepEqual(cardWords('change'), { title: 'Change this skill?', save: 'Change skill' })
    assert.equal(referenceLine, 'A skill is kept as reference material. It gives the bot no new tool.')
    assert.equal(cannotSave, 'An owner or admin of this space can save this.')
    assert.deepEqual(Object.values(fieldLabels), ['Name', 'When to use it', 'Steps'])
    assert.equal(skillNeeds({ ...values, description: '', steps: '' }), 'Say when to use it.')
})

test('only the two proposal tools get this card', () => {
    for (const name of ['skill_propose', 'skill_propose_change', 'skill.propose', 'skill.propose_change'])
        assert.ok(proposesSkill(name), name)
    for (const name of ['skill_load', 'skill_proposed', 'shell', '']) assert.ok(!proposesSkill(name), name)
})

const run = '66666666-6666-4666-8666-666666666666'
const thread = { id: '77777777-7777-4777-8777-777777777777', title: 'Reports' }
const at = '2026-12-22T10:00:00Z'

function history(result, toolName = 'skill_propose', resultRun = run) {
    const row = { threadId: thread.id, createdAt: at, status: 'complete' }
    return projectHistory(thread, { hasEarlier: false, messages: [
        { ...row, id: '10000000-0000-4000-8000-000000000001', role: 'assistant', runId: run, parts: [
            { kind: 'tool_call', toolName, toolCallId: call, arguments: JSON.stringify(values) }] },
        { ...row, id: '10000000-0000-4000-8000-000000000002', role: 'tool', runId: resultRun, parts: [
            { kind: 'tool_result', toolCallId: call, result: JSON.stringify(result), isError: 'error' in result }] },
    ] }, 'owner').messages[0]
}

test('an answered proposal stays in the conversation in place of the tool’s name', () => {
    const saved = history({ saved: true, skill_id: skill, ...values, name: 'export-weekly' })
    assert.deepEqual(saved.skillAnswers, [{ toolCallId: call, saved: true, name: 'export-weekly', skillId: skill }])
    assert.deepEqual(saved.tools, [])
    const declined = history({ error: 'The person declined this call.' })
    assert.deepEqual(declined.skillAnswers, [{ toolCallId: call, saved: false, name: 'export-report' }])
    // It is an answer to read, so it is not folded away with other tool calls.
    assert.equal(toolGroups([{ ...saved, tools: ['one', 'two'] }]).groups.size, 0)
})

test('a proposal nobody was asked about keeps its tool name', () => {
    for (const message of [
        history({ error: 'An owner or admin of this space can save this.' }),
        history({ saved: true, skill_id: 'not-an-id', name: 'x' }),
        history({ saved: true, skill_id: skill, name: 'x' }, 'skill_propose', '88888888-8888-4888-8888-888888888888'),
    ]) {
        assert.equal(message.skillAnswers, undefined)
        assert.deepEqual(message.tools, ['skill_propose'])
    }
    assert.equal(history({ saved: true, skill_id: skill, name: 'x' }, 'other_tool').skillAnswers, undefined)
})
