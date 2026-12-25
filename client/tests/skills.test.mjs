import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { skillActions } from '../src/skillHandlers.ts'
import {
    botsWith, fileSize, importedLine, keysNeeded, originLine, removalWarning, skillCount, skillName, skillNeeds, skillsOn,
} from '../src/skills.ts'
import { readScreen } from '../src/screenRoutes.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    bot: '33333333-3333-4333-8333-333333333333',
    skill: '44444444-4444-4444-8444-444444444444',
}
const scope = { account: 'owner@example.com', space: ids.space }
const root = `/api/spaces/${ids.space}/skills`
const one = `${root}/${ids.skill}`
const onBot = `/api/spaces/${ids.space}/bots/${ids.bot}/skills`
const fields = { name: 'export-report', description: 'Exports the report.', steps: '1. Open it.' }
const detail = {
    id: ids.skill, ...fields, document: '---\nname: export-report\n---\n', botIds: [ids.bot],
    updatedAt: '2026-12-22T10:00:00Z',
}
const summary = { id: ids.skill, name: fields.name, description: fields.description }
// What a server from before imports and proposals leaves out: a person here wrote every skill.
const written = {
    trusted: true, missingKeys: [],
    origin: { source: 'person', bot: null, person: null, at: null, cameFrom: null, commit: null },
}

function problem(status, title) {
    return Response.json({ status, title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(routes) {
    const calls = []
    const saved = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'csrf-token',
        files: { pick: async () => null, save: async file => { saved.push(file) } },
        async fetch(url, init) {
            const requested = new URL(url).pathname
            if (requested === '/api/antiforgery') return Response.json({})
            if (requested === '/api/sign-in') return Response.json({
                userId: 'owner', email: 'owner@example.com', displayName: 'Owner',
                spaces: [
                    { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' },
                    { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'member' },
                ],
            })
            const route = `${init.method} ${requested}`
            calls.push(init.body === undefined ? [route] : [route, JSON.parse(init.body)])
            if (!routes[route]) throw new Error(`unexpected ${route}`)
            return routes[route]()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls, saved }
}

test('the skill actions are registered and match OpenAPI v1', () => {
    const { paths } = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const operations = path => Object.values(paths[path]).map(entry => entry.operationId).filter(Boolean).sort()
    assert.deepEqual(operations('/api/spaces/{spaceId}/skills'), ['CreateSkill', 'ListSkills'])
    assert.deepEqual(operations('/api/spaces/{spaceId}/skills/{skillId}'), ['GetSkill', 'RemoveSkill', 'UpdateSkill'])
    assert.deepEqual(operations('/api/spaces/{spaceId}/bots/{botId}/skills/{skillId}'), ['DisableBotSkill', 'EnableBotSkill'])
    for (const action of skillActions) assert.ok(implementedActions.includes(action), action)
})

test('each action sends one request with only its own fields', async () => {
    const { request, calls } = await signedIn({
        [`GET ${root}`]: () => Response.json({ skills: [{ ...summary, botCount: 1 }], maxCharacters: 20000, maxSkills: null }),
        [`GET ${one}`]: () => Response.json(detail),
        [`GET ${onBot}`]: () => Response.json({ skills: [summary], maxSkills: 20 }),
        [`POST ${root}`]: () => Response.json(detail, { status: 201 }),
        [`PUT ${one}`]: () => Response.json(detail),
        [`DELETE ${one}`]: () => new Response(null, { status: 204 }),
        [`PUT ${onBot}/${ids.skill}`]: () => new Response(null, { status: 204 }),
        [`DELETE ${onBot}/${ids.skill}`]: () => new Response(null, { status: 204 }),
    })
    assert.deepEqual(await request('skills', scope),
        { skills: [{ ...summary, ...written, botCount: 1 }], maxCharacters: 20000, maxSkills: null,
            botsMayPropose: false, botsMayProposeAllowed: false })
    assert.deepEqual(await request('skill', { ...scope, skill: ids.skill }), { ...detail, ...written, files: [] })
    assert.deepEqual(await request('botSkills', { ...scope, bot: ids.bot }),
        { skills: [{ ...summary, trusted: true, missingKeys: [], missingTools: [] }], maxSkills: 20 })
    await request('createSkill', { ...scope, ...fields, source: 'other' })
    await request('updateSkill', { ...scope, ...fields, skill: ids.skill })
    await request('removeSkill', { ...scope, skill: ids.skill })
    await request('switchSkill', { ...scope, bot: ids.bot, skill: ids.skill, on: true })
    await request('switchSkill', { ...scope, bot: ids.bot, skill: ids.skill, on: false })
    assert.deepEqual(calls, [
        [`GET ${root}`], [`GET ${one}`], [`GET ${onBot}`], [`POST ${root}`, fields], [`PUT ${one}`, fields],
        [`DELETE ${one}`], [`PUT ${onBot}/${ids.skill}`], [`DELETE ${onBot}/${ids.skill}`],
    ])
})

test('a refusal keeps the server’s sentence and a lost answer says to check', async () => {
    const limit = 'This space allows at most 200 skills, and already has 200. Remove a skill to make room for another.'
    let answer = () => problem(400, limit)
    const { request } = await signedIn({ [`POST ${root}`]: () => answer(), [`GET ${root}`]: () => answer() })
    const create = () => request('createSkill', { ...scope, ...fields })
    await assert.rejects(create, { message: limit })
    answer = () => problem(409, 'Another skill is already named export-report.')
    await assert.rejects(create, { status: 409, message: 'Another skill is already named export-report.' })
    answer = () => problem(403, 'Forbidden')
    await assert.rejects(create, { status: 403, message: 'Only an owner or admin can change skills.' })
    answer = () => problem(404, 'Not found')
    await assert.rejects(create, { status: 404, message: /no longer available/ })
    answer = () => { throw new TypeError('offline') }
    await assert.rejects(create, { message: /Couldn’t confirm the change/ })
    answer = () => problem(503, 'Starting')
    await assert.rejects(request('skills', scope), { message: 'Couldn’t load skills. Try again.' })
    answer = () => Response.json({ skills: [{ id: ids.skill }] })
    await assert.rejects(request('skills', scope), { message: 'The server’s skills could not be read.' })
})

test('a bad id, missing words or another space send nothing', async () => {
    const { request, calls } = await signedIn({})
    await assert.rejects(request('skill', { ...scope, skill: '../secrets' }), /Choose a skill/)
    await assert.rejects(request('switchSkill', { ...scope, bot: ids.bot, skill: ids.skill }), /Choose whether/)
    await assert.rejects(request('createSkill', { ...scope, name: 'a' }), /Enter a name/)
    await assert.rejects(request('downloadSkill', { ...scope, skill: 'x' }), /Choose a skill/)
    await request('skills', scope).catch(() => {})
    calls.length = 0
    await assert.rejects(request('removeSkill', { ...scope, space: ids.otherSpace, skill: ids.skill }), /another space/)
    assert.deepEqual(calls, [])
})

test('a download saves the archive and returns only a receipt', async () => {
    const bytes = new Uint8Array([80, 75, 3, 4])
    let type = 'application/zip'
    const { request, saved } = await signedIn({
        [`GET ${one}/download`]: () => new Response(bytes, {
            headers: { 'content-type': type, 'content-disposition': 'attachment; filename="export-report.zip"' },
        }),
    })
    const download = () => request('downloadSkill', { ...scope, skill: ids.skill })
    assert.equal(await download(), 'Saved export-report.zip.')
    assert.deepEqual(saved, [{ name: 'export-report.zip', contentType: 'application/zip', bytes }])
    type = 'text/html'
    await assert.rejects(download, /could not be read/)
    assert.equal(saved.length, 1)
})

test('a name is cleaned up while the person types', () => {
    assert.equal(skillName('Export Report'), 'export-report')
    assert.equal(skillName('export '), 'export-')
    assert.equal(skillName(' -Ünicode__name!'), 'nicodename')
    assert.equal(skillName('a  -  b'), 'a-b')
    assert.equal(skillName('x'.repeat(80)).length, 64)
})

test('one line names the first thing missing', () => {
    assert.equal(skillNeeds({ name: '', description: '', steps: '' }), 'Enter a name.')
    assert.equal(skillNeeds({ ...fields, name: 'export-' }), 'End the name with a letter or a number.')
    assert.equal(skillNeeds({ ...fields, description: ' ' }), 'Say when to use it.')
    assert.equal(skillNeeds({ ...fields, steps: '\n' }), 'Write the steps.')
    assert.equal(skillNeeds(fields), undefined)
})

test('the count shows only near the limit and counts characters', () => {
    const empty = skillCount({ ...fields, steps: 'x'.repeat(1000) }, 1000).used - 1000
    const at = length => skillCount({ ...fields, steps: '😀'.repeat(length - empty) }, 1000)
    assert.equal(at(899), undefined)
    assert.deepEqual(at(900), { used: 900, limit: 1000, over: false })
    assert.deepEqual(at(1001), { used: 1001, limit: 1000, over: true })
    assert.equal(skillCount({ ...fields, steps: 'x'.repeat(90000) }, null), undefined)
    // A saved file holds frontmatter the fields do not show, and that counts too.
    const saved = { ...detail, document: `---\nname: a\n---\n${'y'.repeat(950)}` }
    assert.ok(skillCount(saved, 1000, saved).used === [...saved.document].length)
})

test('counts and the removal warning read as sentences', () => {
    assert.deepEqual([0, 1, 3].map(botsWith), ['No bots', '1 bot', '3 bots'])
    assert.deepEqual([0, 1, 3].map(skillsOn), ['No skills', '1 skill', '3 skills'])
    assert.equal(removalWarning([]), undefined)
    assert.equal(removalWarning(['Ada']), '1 bot loses it: Ada.')
    assert.equal(removalWarning(['Ada', 'Bo']), '2 bots lose it: Ada, Bo.')
})

test('Skills has its own destination and accepts the old Connections bookmark', () => {
    assert.deepEqual(readScreen('/skills'), { tab: 'Skills' })
    assert.deepEqual(readScreen('/connections/skills'), { tab: 'Skills' })
    assert.equal(readScreen('/connections/skills/other'), undefined)
})

test('the library says where a skill came from, how far it is trusted and which keys it lacks', async () => {
    const at = '2026-12-22T10:00:00Z'
    const origin = { source: 'import', bot: null, person: 'Ada', at, cameFrom: 'github.com/acme/skills',
        url: 'https://github.com/acme/skills', commit: 'a'.repeat(40) }
    const { request, calls } = await signedIn({
        [`GET ${root}`]: () => Response.json({ skills: [{ ...summary, botCount: 0, trusted: false, origin, missingKeys: ['REPORT_KEY'] }],
            maxCharacters: null, maxSkills: null, botsMayPropose: false, botsMayProposeAllowed: true }),
        [`PUT ${root}/bot-proposals`]: () => Response.json({ enabled: true }),
    })
    const library = await request('skills', scope)
    const [kept] = library.skills
    assert.equal(kept.trusted, false)
    assert.equal(kept.origin.url, undefined, 'an address from outside is never handed to a screen as a link')
    assert.equal(originLine(kept.origin), 'From github.com/acme/skills')
    assert.equal(importedLine(kept.origin), 'Imported by Ada on Dec 22, 2026')
    assert.equal(keysNeeded(kept.missingKeys), 'Needs REPORT_KEY')
    assert.deepEqual([library.botsMayPropose, library.botsMayProposeAllowed], [false, true])
    assert.equal(await request('letBotsPropose', { ...scope, on: true }), null)
    assert.deepEqual(calls.at(-1), [`PUT ${root}/bot-proposals`, { enabled: true }])
    await assert.rejects(request('letBotsPropose', scope), /Choose whether/)
})

test('a proposed skill names the bot and the person who approved it', () => {
    const origin = { source: 'bot', bot: 'Scout', person: 'Ada', at: '2026-12-22T10:00:00Z', cameFrom: null, commit: null }
    assert.equal(originLine(origin), 'Proposed by Scout, approved by Ada on Dec 22, 2026')
    assert.equal(originLine({ ...origin, bot: null, person: null, at: null }), 'Proposed by a bot, approved by a former member')
    assert.equal(originLine({ ...origin, source: 'person' }), undefined)
    assert.equal(keysNeeded([]), undefined)
})

test('file sizes read as words', () => {
    assert.deepEqual([1, 812, 1229, 20480, 3 * 1024 * 1024].map(fileSize), ['1 byte', '812 bytes', '1.2 KB', '20 KB', '3 MB'])
})
