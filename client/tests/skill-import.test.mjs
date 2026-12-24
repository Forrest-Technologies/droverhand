import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { validateExtensionText, readExtensionParts } from '../src/extensions.ts'
import { asksForLine, hiddenLine, replacementLine } from '../src/importReview.ts'

const space = '99999999-9999-4999-8999-999999999999'
const extension = '55555555-5555-4555-8555-555555555555'
const scope = { account: 'owner@example.com', space }
const root = `/api/spaces/${space}/skills`
const skill = {
    folder: 'export', name: 'export', description: 'Exports the report.', document: '---\nname: export\n---\nOpen it.',
    files: [{ path: 'scripts/run.py', size: 812, text: 'print(1)' }, { path: 'assets/logo.png', size: 90, text: null }],
    hiddenCharacters: 2, license: 'MIT', compatibility: null, asksFor: ['Bash(git:*)'], needs: ['REPORT_KEY'],
    replaces: { trusted: true, document: 'old', changes: [{ path: 'SKILL.md', change: 'changed' }] },
}
const review = { cameFrom: 'github.com/acme/skills', commit: 'a'.repeat(40), found: [], skills: [skill], reviewed: 'one' }
const kept = {
    id: '44444444-4444-4444-8444-444444444444', name: 'export', description: 'Exports the report.', steps: 'Open it.',
    document: 'x', botIds: [], updatedAt: '2026-12-22T10:00:00Z', trusted: false, missingKeys: ['REPORT_KEY'],
    origin: { source: 'import', person: 'Ada', at: '2026-12-22T10:00:00Z', cameFrom: 'github.com/acme/skills' },
    files: [{ path: 'scripts/run.py', size: 812 }],
}
const zip = new Uint8Array([80, 75, 3, 4, 9])

function problem(status, title) {
    return Response.json({ status, title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(routes, pick = async () => bytesHandle({ name: 'my skill.zip', bytes: zip })) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'csrf-token',
        files: { pick },
        async fetch(url, init) {
            const { pathname, search } = new URL(url)
            if (pathname === '/api/antiforgery') return Response.json({})
            if (pathname === '/api/sign-in') return Response.json({
                userId: 'owner', email: 'owner@example.com', displayName: 'Owner',
                spaces: [{ id: space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' }],
            })
            if (pathname.endsWith('/files/rules')) return Response.json({ maxFileBytes: 100 })
            calls.push([init.method + ' ' + pathname, search,
                typeof init.body === 'string' ? JSON.parse(init.body) : init.body && [...init.body]])
            return (routes[init.method + ' ' + pathname] ?? (() => { throw new Error('unexpected ' + pathname) }))()
        },
    })
    await signIn(request)
    return { request, calls }
}

function signIn(request) {
    return request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
}

test('a link is reviewed first, and the import sends that review back', async () => {
    const { request, calls } = await signedIn({
        [`POST ${root}/import/review`]: () => Response.json(review),
        [`POST ${root}/import`]: () => Response.json({ skills: [kept], review: null }),
    })
    const link = 'https://github.com/acme/skills/tree/main/export'
    const shown = await request('reviewSkillImport', { ...scope, link })
    assert.deepEqual(shown, review)
    const result = await request('importSkills', { ...scope, link, folders: ['export'], reviewed: shown.reviewed })
    assert.equal(result.review, null)
    assert.deepEqual(result.skills.map(row => [row.name, row.trusted, row.files.length]), [['export', false, 1]])
    // The address goes in the body, never in this server's own address.
    assert.deepEqual(calls, [
        [`POST ${root}/import/review`, '', { link, folders: [] }],
        [`POST ${root}/import`, '', { link, folders: ['export'], reviewed: 'one' }],
    ])
    await assert.rejects(request('reviewSkillImport', scope), { message: 'Enter a link or choose a file.' })
})

test('a source with several skills lists them, with the reason one cannot be picked', async () => {
    const found = [{ folder: 'export', name: 'export', description: 'Exports.', problem: null },
        { folder: 'odd', name: null, description: null, problem: 'The name in this SKILL.md cannot be used.' }]
    const { request } = await signedIn({
        [`POST ${root}/import/review`]: () => Response.json({ ...review, skills: [], found }),
    })
    assert.deepEqual((await request('reviewSkillImport', { ...scope, link: 'https://example.com/a.zip' })).found, found)
})

test('a source that changed after the review comes back as a new review', async () => {
    const { request } = await signedIn({
        [`POST ${root}/import`]: () => Response.json({ skills: [], review: { ...review, reviewed: 'two' } }),
    })
    const result = await request('importSkills', { ...scope, link: 'https://example.com/a.zip', reviewed: 'one' })
    assert.deepEqual([result.skills, result.review.reviewed], [[], 'two'])
})

test('a skill in an extension is named by its place in the list', async () => {
    const { request, calls } = await signedIn({ [`POST ${root}/import/review`]: () => Response.json(review) })
    await request('reviewSkillImport', { ...scope, extension, part: 0 })
    assert.deepEqual(calls[0][2], { extensionId: extension, part: 0, folders: [] })
})

test('a file is sent whole for the review and the same bytes again for the import', async () => {
    const { request, calls } = await signedIn({
        [`POST ${root}/import-file/review`]: () => Response.json(review),
        [`POST ${root}/import-file`]: () => Response.json({ skills: [kept], review: null }),
    })
    const chosen = await request('chooseSkillFile', scope)
    assert.equal(chosen.name, 'my skill.zip')
    assert.deepEqual(Object.keys(chosen), ['file', 'name'])
    const shown = await request('reviewSkillImport', { ...scope, file: chosen.file, folders: ['a b', 'c'] })
    await request('importSkills', { ...scope, file: chosen.file, folders: ['a b', 'c'], reviewed: shown.reviewed })
    assert.deepEqual(calls, [
        [`POST ${root}/import-file/review`, '?name=my%20skill.zip&folders=a%20b&folders=c', [...zip]],
        [`POST ${root}/import-file`, '?name=my%20skill.zip&folders=a%20b&folders=c&reviewed=one', [...zip]],
    ])
    await assert.rejects(request('importSkills', { ...scope, file: chosen.file, reviewed: 'one' }), { message: 'Choose the file again.' })
})

test('a file that is too large or a cancelled choice sends nothing', async () => {
    const picks = [null, { problem: 'The file could not be opened.' }, bytesHandle({ name: 'big.zip', bytes: new Uint8Array(101) })]
    const { request, calls } = await signedIn({}, async () => picks.shift())
    assert.equal(await request('chooseSkillFile', scope), null)
    await assert.rejects(request('chooseSkillFile', scope), { message: 'The file could not be opened.' })
    await assert.rejects(request('chooseSkillFile', scope), { message: 'This file is larger than the most this server takes.' })
    assert.deepEqual(calls, [])
})

test('the file stays for another try after a failure, and is forgotten once the person signs out', async () => {
    let answer = () => { throw new TypeError('offline') }
    const { request } = await signedIn({
        [`POST ${root}/import-file/review`]: () => answer(),
    })
    const { file } = await request('chooseSkillFile', scope)
    await assert.rejects(request('reviewSkillImport', { ...scope, file }))
    answer = () => new Response('', { status: 413 })
    await assert.rejects(request('reviewSkillImport', { ...scope, file }), { message: 'This file is larger than the most this server takes.' })
    answer = () => problem(400, 'No SKILL.md found at this address.')
    await assert.rejects(request('reviewSkillImport', { ...scope, file }), { message: 'No SKILL.md found at this address.' })
    answer = () => Response.json(review)
    assert.equal((await request('reviewSkillImport', { ...scope, file })).reviewed, 'one')
    await request('logout')
    await signIn(request)
    await assert.rejects(request('importSkills', { ...scope, file, reviewed: 'one' }), { message: 'Choose the file again.' })
})

test('each refusal keeps the server’s sentence', async () => {
    let answer
    const { request } = await signedIn({ [`POST ${root}/import/review`]: () => answer() })
    const look = () => request('reviewSkillImport', { ...scope, link: 'https://example.com/a.zip' })
    for (const title of [
        'Use a link that starts with https://.',
        'This address could not be reached.',
        'Nothing public was found at this address.',
        'No SKILL.md found at this address.',
        'This archive has a file path that is not safe to use.',
        'This skill has 300 files. This server lets a skill have at most 200.',
        'This file is larger than this server lets a skill import be (10 MB).',
    ]) {
        answer = () => problem(400, title)
        await assert.rejects(look, { status: 400, message: title })
    }
    answer = () => problem(404, 'Not found')
    await assert.rejects(look, { message: 'That extension or its skill is no longer available.' })
    answer = () => { throw new TypeError('offline') }
    await assert.rejects(look, { message: 'Couldn’t fetch the skill. Try again.' })
    answer = () => problem(403, 'Forbidden')
    await assert.rejects(look, { message: 'Only an owner or admin can change skills.' })
})

test('the review says what it asks for, what is hidden and what it replaces', () => {
    assert.equal(asksForLine(['Bash(git:*)', 'Read']), 'Asks for: Bash(git:*), Read. Importing it grants none of them.')
    assert.equal(hiddenLine(1), '1 hidden character is shown as its code.')
    assert.equal(hiddenLine(2), '2 hidden characters are shown as their codes.')
    assert.equal(replacementLine({ ...skill, replaces: null }), undefined)
    assert.equal(replacementLine(skill), 'This replaces export, which a person here wrote.')
    assert.equal(replacementLine({ ...skill, replaces: { ...skill.replaces, trusted: false } }), 'This replaces export.')
    assert.equal(replacementLine({ ...skill, replaces: { ...skill.replaces, changes: [] } }),
        'export is already in this space with the same files.')
})

test('an extension file may hold skills, each as one SKILL.md', () => {
    const file = parts => JSON.stringify({ version: 2, id: 'sample.skills', name: 'Skills', contents: parts })
    const part = { kind: 'skill', document: '---\nname: a\ndescription: b\n---\nc' }
    assert.ok(validateExtensionText(file([part])))
    assert.throws(() => validateExtensionText(file([{ ...part, files: [] }])))
    assert.throws(() => validateExtensionText(file([{ kind: 'skill' }])))
    assert.throws(() => validateExtensionText(file(Array(21).fill(part))))
    assert.deepEqual(readExtensionParts({ skills: [{ name: 'a', description: 'b' }] }).skills, [{ name: 'a', description: 'b' }])
    assert.deepEqual(readExtensionParts({}).skills, [])
})
