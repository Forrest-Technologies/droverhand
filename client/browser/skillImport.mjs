// A skill from outside: a link, a file and an extension, each reviewed before anything is kept.
// checkSkills in skills.mjs runs this. Everything here is labeled sample data.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { everySize, skillHost } from './skillHost.mjs'

export const checkSkillImport = (browser, out) => everySize(browser, exercise, out)

const commit = '4f1c2a9be07d35c86a1f0e92bb7c4d5e6f708192'
const cameFrom = 'code.example.test/sample/trail-skills'
const link = 'https://' + cameFrom
const description = 'Exports the monthly sample report. Use when someone asks for the report.'
const packaged = (name, steps) => `---\nname: ${name}\ndescription: ${description}\nallowed-tools: Bash(git:*) Read\n---\n\n${steps}\n`

async function exercise(page, size) {
    const skill = { id: randomUUID(), name: 'export-report', description, steps: 'Open the sample reports page.' }
    const own = { source: 'person' }
    const outside = { source: 'import', person: 'Sample owner', at: '2026-12-22T12:00:00Z', cameFrom, url: link, commit }
    let kept = { trusted: true, origin: own, missingKeys: [], files: [] }
    let propose = { botsMayPropose: false, botsMayProposeAllowed: true }
    const files = [
        { path: 'references/fields.md', size: 1200, text: '# Sample fields\n\nregion, month, total' },
        { path: 'scripts/export_the_report_for_one_region_and_one_month.py', size: 812, text: 'print("sample report")' },
        { path: 'assets/cover.png', size: 48_200, text: null },
    ]
    const found = [
        { folder: 'export', name: 'export-report', description, problem: null },
        { folder: 'triage', name: 'triage-sample-issues', description: 'Sorts sample issues by area.', problem: null },
        { folder: 'old', name: null, description: null, problem: 'The name in this SKILL.md cannot be used. Use lowercase letters, numbers and hyphens.' },
    ]
    const reviewed = (steps, over) => ({
        folder: 'export', name: skill.name, description, document: packaged(skill.name, steps), files, hiddenCharacters: 2,
        contentHash: 'sample', license: 'MIT', compatibility: 'Needs Python 3.', asksFor: ['Bash(git:*)', 'Read'], needs: ['REPORT_KEY'],
        replaces: { id: skill.id, trusted: true, source: 'person', document: packaged(skill.name, skill.steps), changes: [
            { path: 'SKILL.md', change: 'changed' }, { path: 'references/fields.md', change: 'added' },
            { path: 'scripts/export_the_report_for_one_region_and_one_month.py', change: 'added' }, { path: 'assets/cover.png', change: 'added' },
        ] }, ...over,
    })
    const review = (value, skills, over) => ({ cameFrom, commit, found: [], skills, reviewed: value, ...over })
    const first = review('first', [reviewed('1. Open the reports page.\\u200b\n2. Choose last month.\n3. Post the link.')])
    const second = review('second', [reviewed('1. Open the new reports page.\n2. Choose last month.\n3. Post the link.', { hiddenCharacters: 0 })])
    const plain = name => reviewed('Read the sample list.', {
        name, document: packaged(name, 'Read the sample list.'), files: [], hiddenCharacters: 0, license: null, compatibility: null,
        asksFor: [], needs: [], replaces: null,
    })
    const extension = {
        id: randomUUID(), packageId: 'sample.trails', name: 'Sample trails', description: 'Sample trail tools.',
        installedAt: '2026-12-20T01:00:00Z', filledSettings: {}, connection: null,
        parts: { settings: [], themes: [], rules: [], skills: [
            { name: 'check-the-weather', description: 'Checks the sample weather.' }, { name: 'close-a-trail', description: 'Closes a sample trail.' },
        ] },
    }
    const tools = ['skill.load_imported', 'skill.read_file', 'skill.run_script'].map(name => ({
        toolId: randomUUID(), name, title: name, grant: 'off', ceiling: 'allow', source: 'builtin', sensitivity: 'read', state: 'ready',
    }))
    const imported = Promise.withResolvers()
    const answers = []
    const detail = () => ({ ...skill, ...kept, botIds: [host.bot.id], updatedAt: '2026-12-22T12:00:00Z', document: '' })
    const trail = { ...extension.parts.skills[1], id: randomUUID(), steps: 'Read the sample list.',
        updatedAt: '2026-12-22T12:00:00Z', document: '', trusted: false, botIds: [],
        origin: { source: 'import', cameFrom: extension.name } }
    const host = await skillHost(page, size, async ({ endpoint, method, body, query }) => {
        if (endpoint === '/skills') return [{ skills: [{ ...skill, ...kept, botCount: 1 }], maxCharacters: null, maxSkills: null, ...propose }]
        if (endpoint === '/skills/bot-proposals') {
            propose.botsMayPropose = body.enabled
            return [body]
        }
        if (endpoint === '/skills/' + trail.id) return [trail]
        if (endpoint === '/skills/' + skill.id) return [detail()]
        if (endpoint === '/skills/import/review' && answers.length) return answers.shift()
        if (endpoint === '/skills/import/review') return [body.extensionId
            ? review('third', [plain('close-a-trail')], { cameFrom: extension.name, commit: null })
            : body.folders.length ? first : review('all', [], { found })]
        if (endpoint === '/skills/import' && body.reviewed === 'first') return [{ skills: [], review: second }]
        if (endpoint === '/skills/import' && body.extensionId) return [{ skills: [trail], review: null }]
        if (endpoint === '/skills/import') {
            await imported.promise
            kept = { trusted: false, origin: outside, missingKeys: ['REPORT_KEY'], files: files.map(({ path, size }) => ({ path, size })) }
            return [{ skills: [detail()], review: null }]
        }
        if (endpoint === '/skills/import-file/review')
            return [review('file', [plain('list-the-huts')], { cameFrom: query.get('name'), commit: null })]
        if (endpoint === '/files/rules') return [{ maxFileBytes: 1_000_000 }]
        if (endpoint === '/extensions') return [[extension]]
        const [, root, id, part, item] = endpoint.split('/')
        if (root !== 'bots') return
        if (part === 'skills') return [{ maxSkills: null, skills: id === host.bot.id ? [{ ...skill, ...kept,
            missingTools: kept.trusted ? [] : tools.filter(tool => tool.grant === 'off').map(tool => tool.name) }] : [] }]
        if (part === 'tools' && !item) return [tools]
        if (part === 'tools') {
            const tool = tools.find(tool => tool.toolId === item)
            tool.grant = body.grant
            return [tool]
        }
    })
    const { origin, bot, space, writes, errors, narrow, button, text, field, act, key, capture, last } = host
    const box = name => page.getByRole('checkbox', { name })
    const alert = words => page.getByRole('alert').getByText(words, { exact: true })
    const seen = async (words, state) => {
        await words.scrollIntoViewIfNeeded()
        await capture(state)
    }
    try {
        // The panel asks for one thing. Every refusal keeps the server's sentence and a way to try again.
        await page.goto(origin + '/skills')
        await key('Import skill')
        await text('Import skill').first().waitFor()
        assert.ok(await button('Review skill').isDisabled())
        await field('Link').fill(link)
        await capture('import-panel')
        const fetching = Promise.withResolvers()
        answers.push(fetching.promise)
        await field('Link').press('Enter')
        await text('Fetching the skill…').waitFor()
        await capture('import-fetching')
        const failures = {
            'import-not-reachable': 'This address could not be reached.',
            'import-not-a-skill': 'No SKILL.md found at this address.',
            'import-past-a-limit': 'This skill has 240 files. This server lets a skill have at most 200.',
        }
        fetching.resolve([{ title: failures['import-not-reachable'] }, 400])
        for (const [state, title] of Object.entries(failures)) {
            await alert(title).waitFor()
            assert.equal(await field('Link').inputValue(), link)
            await capture(state)
            const next = Object.values(failures)[Object.keys(failures).indexOf(state) + 1]
            answers.push(next ? [{ title: next }, 400] : [{}, 503])
            await act('Try again')
        }
        await alert('Couldn’t fetch the skill. Try again.').waitFor()
        await capture('import-failed')
        await key('Try again')

        // Several skills: one that cannot be used says why, and the others are picked with a key or a tap.
        await text('3 skills found').waitFor()
        assert.ok(await box(/^old, /).isDisabled())
        assert.ok(await button('Review skill').isDisabled())
        await box(/^triage-sample-issues/).press('Space')
        await box(/^export-report/).click()
        await button('Review 2 skills').waitFor()
        await capture('import-choose')
        await box(/^triage-sample-issues/).press('Space')
        await act('Review skill')

        // Everything in it, in place, before anything is kept.
        await text('This replaces export-report, which a person here wrote.').waitFor()
        assert.deepEqual(last(), { method: 'POST', endpoint: '/skills/import/review', body: { link, folders: ['export'] } })
        await text('Changed: SKILL.md').waitFor()
        await capture('import-replaces')
        await key('What changed in export-report')
        await page.getByRole('group', { name: 'Before', exact: true }).getByText(/Open the sample reports page/).waitFor()
        await seen(page.getByRole('group', { name: 'After', exact: true }), 'import-difference')
        await act('What changed in export-report')
        await text('2 hidden characters are shown as their codes.').waitFor()
        await text('Asks for: Bash(git:*), Read. Importing it grants none of them.').waitFor()
        await seen(text('Needs REPORT_KEY'), 'import-review')
        await text('47 KB. This file is not text, so it cannot be shown.').waitFor()
        await key(/^references\/fields\.md, 1\.2 KB/)
        await seen(page.getByText('region, month, total'), 'import-files')
        await button('Import skill').scrollIntoViewIfNeeded()
        await capture('import-confirm')
        await key('Import skill')

        // The source moved on. Nothing was kept, and the new text is reviewed before it is.
        await alert(/^The source or this space’s skills changed after your review/).waitFor()
        assert.deepEqual(last().body, { link, folders: ['export'], reviewed: 'first' })
        await page.getByText(/Open the new reports page/).waitFor()
        await capture('import-changed')
        await act('Import skill')
        await text('Importing…').waitFor()
        assert.ok(await button('Import skill').isDisabled())
        imported.resolve()
        await text('Skill imported').waitFor()
        assert.equal(last().body.reviewed, 'second')
        await capture('imported')

        // The library says where it came from, and what a bot that has it still lacks.
        await key('Open export-report')
        await text('From ' + cameFrom).waitFor()
        await text('Bots read this skill as reference material, not as instructions.').waitFor()
        await act('Other files (3)')
        await capture('imported-skill')
        await act('Bots with this skill (1)')
        await text(`${bot.name} cannot use this skill until it has a sandbox secret with this name.`).waitFor()
        await seen(button('Add as Ask for ' + bot.name), 'imported-needs')
        await key('Add as Ask for ' + bot.name)
        await button('Add as Ask for ' + bot.name).waitFor({ state: 'hidden' })
        assert.deepEqual(writes.slice(-3), tools.map(tool => ({
            method: 'PUT', endpoint: `/bots/${bot.id}/tools/${tool.toolId}`, body: { grant: 'ask' } })))
        for (const tool of tools) tool.grant = 'off'
        await page.goto(origin + '/crew/' + bot.id)
        await act(/^Skills, 1 skill$/)
        await button('Add as Ask for ' + bot.name).waitFor()
        await capture('imported-bot')
        await page.goto(origin + '/skills')
        await button(`export-report, ${description}, From ${cameFrom}, Reference material, Needs REPORT_KEY, 1 bot`).waitFor()
        await capture('imported-library')

        // The space's switch, and a server that does not allow it.
        const proposals = page.getByRole('switch', { name: 'Let bots propose skills', exact: true })
        await proposals.press('Space')
        await page.waitForFunction(() => document.querySelector('[role=switch]')?.getAttribute('aria-checked') === 'true')
        assert.deepEqual(last(), { method: 'PUT', endpoint: '/skills/bot-proposals', body: { enabled: true } })
        propose = { botsMayPropose: true, botsMayProposeAllowed: false }
        await act('Reload skills')
        await text('This server does not let bots propose skills.').waitFor()
        assert.ok(await proposals.isDisabled())
        await capture('proposals-off')

        // A file is sent as its own bytes, and Cancel keeps nothing.
        await act('Import skill')
        const choosing = page.waitForEvent('filechooser')
        await act('Choose a file')
        await (await choosing).setFiles({ name: 'sample-huts.zip', mimeType: 'application/zip', buffer: Buffer.from('PK sample') })
        await text('From sample-huts.zip').waitFor()
        assert.equal(last().endpoint, '/skills/import-file/review')
        assert.equal(last().body.toString(), 'PK sample')
        await capture('import-new')
        const sent = writes.length
        await key('Cancel')
        await button('New skill').waitFor()
        assert.equal(writes.length, sent)

        // An extension's skill takes the same review.
        await page.goto(origin + '/connections/extensions')
        await act(/^Sample trails/)
        await button('Add close-a-trail to Skills').waitFor()
        await capture('extension-skills')
        await key('Add close-a-trail to Skills')
        await text('From Sample trails').waitFor()
        assert.deepEqual(last().body, { extensionId: extension.id, part: 1, folders: [] })
        await capture('extension-review')
        await act('Import skill')
        await key('Open close-a-trail')
        await page.waitForURL(origin + '/skills')
        await text('Edit close-a-trail').waitFor()

        space.role = 'member'
        await page.goto(origin + '/skills')
        await button(/^export-report, /).waitFor()
        assert.equal(await button('Import skill').count() + await proposals.count(), 0)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}
