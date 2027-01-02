// A project member works through the shared browser entry with a sample board.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { openMore } from './playwright.mjs'

export async function checkProjectBoard(browser, origin, storageState, shots) {
    for (const width of [360, 1440]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({ storageState, colorScheme, viewport: { width, height: 860 } })
            try {
                await exercise(await context.newPage(), origin, width, colorScheme, shots)
            } finally {
                await context.close()
            }
        }
    }
}

async function exercise(page, origin, width, scheme, shots) {
    page.setDefaultTimeout(8000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    const keyboard = scheme === 'light'
    const act = name => keyboard ? button(name).press('Enter') : button(name).click()
    const tap = locator => keyboard ? locator.press('Enter') : locator.click()
    const project = {
        id: randomUUID(), name: 'Sample release plan', instructions: '', boardsAllowed: true,
        showProjectBoards: false, boardEnabled: true, hasBoardHistory: true, closedAt: null,
    }
    const base = '/projects/' + project.id
    const botId = randomUUID()
    const account = { id: randomUUID(), login: 'sample', hostName: 'Sample host', host: 'sample', kind: 'organization',
        usesPersonalAccess: false, isPersonal: false, bots: [{ botId, botName: 'Sample bot 1844', access: 'read', repositories: ['release'] }], connectedAt: new Date().toISOString(), connectedBy: null, label: null }
    const installation = { accountId: randomUUID(), name: 'sample/installed' }
    const installed = [installation]
    const source = { id: randomUUID(), name: 'sample/release', finishMerge: false }
    const change = { id: randomUUID(), kind: 'open', sourceId: source.id, key: '24', head: 'abcd123456', card: 1, confirmed: false, confirmable: true }
    let boardsOff = false
    let paused = false
    const captures = []
    let deskNeeds = []
    let connected = false
    await page.route('**/api/spaces/*/git', route => route.fulfill({ json: { hosts: [], accounts: [account] } }))
    await page.route('**/api/spaces/*/git/accounts/*/repositories', route =>
        route.fulfill({ json: [{ name: 'release', isPrivate: true }] }))
    const pending = Promise.withResolvers()
    const cards = []
    let reads = 0
    const title = 'Sample review of release notes for a change that affects every supported device'
    await page.route('**/api/spaces/*/bots', route => route.fulfill({ json: [
        { id: botId, name: 'Sample bot 1844', handle: 'sample-bot-1844', status: 'active', model: 'sample' },
    ] }))
    await page.route('**/api/spaces/*/captures', route => {
        if (route.request().method() === 'GET') return route.fulfill({ json: captures })
        const body = route.request().postDataJSON()
        const saved = { id: randomUUID(), body: body.body, source: 'desk', createdAt: new Date().toISOString() }
        captures.push(saved)
        deskNeeds = [{ kind: 'capture', sourceId: saved.id, projectId: '00000000-0000-0000-0000-000000000000',
            projectName: '', title: saved.body, action: 'File or discard', spaceId: 'space' }]
        return route.fulfill({ json: saved })
    })
    await page.route('**/api/spaces/*/captures/*/file', route => {
        const capture = captures[0]
        if (capture) {
            captures.length = 0
            deskNeeds = []
            cards.push({ title: 'Sample notes', body: capture.body, number: 1, revision: 1, stage: 'planned', blocked: '', summary: '',
                memberId: null, botId: null, parents: [], comments: [], more: false, resumeStage: null,
                needsReview: false, reviewUserId: null, hasLiveRun: false, liveRunId: null, liveThreadId: null,
                assigneeUnavailable: false })
        }
        return route.fulfill({ json: {
            id: capture?.id ?? randomUUID(), body: capture?.body ?? '', source: capture?.source ?? 'desk',
            sourceRef: null, isIdea: false, filedAt: new Date().toISOString(), filedProjectId: project.id,
            filedNumber: 1, discardedAt: null, createdAt: capture?.createdAt ?? new Date().toISOString(),
        } })
    })
    await page.route('**/api/spaces/*/projects/settings', route => {
        if (boardsOff) return route.fulfill({ status: 404, json: { title: 'Project boards are off in this space.', code: 'boards_disabled' } })
        return route.fulfill({ json: { projectQuietDays: 7 } })
    })
    await page.route('**/api/spaces/*/projects/desk', route => {
        if (boardsOff) return route.fulfill({ status: 404, json: { title: 'Project boards are off in this space.', code: 'boards_disabled' } })
        return route.fulfill({ json: {
            needsYou: deskNeeds, myWork: [], closedCount: 0, closedProjects: [], captures, quietDays: 7,
            repositoriesAllowed: true,
            inFlight: [{ id: project.id, name: project.name, status: cards.length ? 'planned' : 'no_work_yet',
                workingCount: 0, blockedCount: 0, lastMovedAt: new Date().toISOString(), quiet: false }],
        } })
    })
    await page.route('**/api/spaces/*/projects**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname.split('/').slice(4).join('/')
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === 'projects') return reply([project])
        if (path === 'projects/settings') {
            if (boardsOff) return reply({ title: 'Project boards are off in this space.', code: 'boards_disabled' }, 404)
            return reply({ projectQuietDays: 7 })
        }
        if (path === 'projects/desk') {
            if (boardsOff) return reply({ title: 'Project boards are off in this space.', code: 'boards_disabled' }, 404)
            return reply({
                needsYou: deskNeeds, myWork: [], closedCount: 0, closedProjects: [], captures, quietDays: 7,
                repositoriesAllowed: true,
                inFlight: [{ id: project.id, name: project.name, status: cards.length ? 'planned' : 'no_work_yet',
                    workingCount: 0, blockedCount: 0, lastMovedAt: new Date().toISOString(), quiet: false }],
            })
        }
        if (path === 'captures' && request.method() === 'POST') {
            const body = request.postDataJSON()
            const saved = { id: randomUUID(), body: body.body, source: 'desk', createdAt: new Date().toISOString() }
            captures.push(saved)
            deskNeeds = [{ kind: 'capture', sourceId: saved.id, projectId: '00000000-0000-0000-0000-000000000000',
                projectName: '', title: saved.body, action: 'File or discard', spaceId: 'space' }]
            return reply(saved)
        }
        return route.continue()
    })
    await page.route('**/api/spaces/*/threads/*', route => route.fulfill({ json: {
        id: new URL(route.request().url()).pathname.split('/').at(-1), botId, isMain: false, isShared: false,
    } }))
    await page.route('**/api/spaces/*' + base + '**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname.split(base)[1]
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '') return reply(project)
        if (path === '/threads' || path === '/files') return reply([])
        if (path === '/board' && request.method() === 'PUT') {
            project.boardEnabled = request.postDataJSON().enabled
            return reply({ enabled: project.boardEnabled })
        }
        if (path === '/board') {
            reads += 1
            return reply({ cards, members: [{ id: randomUUID(), userId: cards[0]?.reviewUserId, name: 'Sample 1844' }].filter(row => row.userId),
                repositoriesAllowed: true, droppedCount: cards.filter(card => card.stage === 'dropped').length, closedAt: project.closedAt })
        }
        if (path === '/board/repositories') {
            if (request.method() === 'POST') {
                if (request.postDataJSON().repository === 'installed') {
                    assert.equal(request.postDataJSON().accountId, installation.accountId)
                    assert.equal(request.postDataJSON().reviewBotId, null)
                    return reply({ title: 'Repository unavailable.' }, 409)
                }
                assert.equal(request.postDataJSON().repository, 'release')
                assert.equal(request.postDataJSON().reviewBotId, keyboard ? botId : null)
                source.reviewBotId = request.postDataJSON().reviewBotId
                connected = true
                return reply(source)
            }
            source.automationEnabled = !paused
            change.confirmable = !paused && !change.confirmed
            return reply(connected ? { installed, sources: [{ ...source, automationEnabled: !paused }], activity: [change] } : { installed, sources: [], activity: [] })
        }
        if (path === '/board/repositories/' + source.id + '/confirm/' + change.id) {
            change.confirmed = true
            change.confirmable = false
            return route.fulfill({ status: 204 })
        }
        if (path === '/board/repositories/' + source.id + '/enable') {
            paused = false
            source.automationEnabled = true
            return reply({ ...source, automationEnabled: true, finishMerge: false, reviewBotId: source.reviewBotId ?? null })
        }
        if (path === '/board/repositories/' + source.id && request.method() === 'DELETE') {
            connected = false
            return route.fulfill({ status: 204 })
        }
        if (path === '/board/cards') {
            const { title, body, blocked } = request.postDataJSON()
            cards.push({ title, body, number: 1, revision: 1, stage: blocked ? 'blocked' : 'planned', blocked: blocked || '', summary: '',
                memberId: null, botId: null, parents: [], comments: [], more: false, resumeStage: blocked ? 'planned' : null,
                needsReview: false, reviewUserId: null, hasLiveRun: false, liveRunId: null, liveThreadId: null,
                assigneeUnavailable: false })
            return reply(cards[0])
        }
        if (path === '/board/cards/1') {
            if (request.method() === 'PUT') {
                const { startBot, ...fields } = request.postDataJSON()
                Object.assign(cards[0], fields, { revision: cards[0].revision + 1 })
                if (startBot) cards[0].stage = 'working'
                if (fields.stage === 'blocked') cards[0].resumeStage = 'working'
                if (fields.stage === 'complete' || fields.stage === 'dropped') {
                    cards[0].needsReview = false
                    cards[0].reviewUserId = null
                }
            }
            return reply(cards[0])
        }
        if (path === '/board/cards/1/review') {
            const decision = request.postDataJSON()
            if (decision.comment) cards[0].comments = [{ id: randomUUID(), author: 'Sample 1844', body: decision.comment, createdAt: new Date().toISOString() }]
            cards[0].needsReview = false
            cards[0].reviewUserId = null
            cards[0].revision += 1
            return reply(cards[0])
        }
        if (path === '/board/cards/1/unblock') {
            cards[0].stage = cards[0].resumeStage || 'planned'
            cards[0].blocked = ''
            cards[0].resumeStage = null
            cards[0].revision += 1
            return reply(cards[0])
        }
        if (path === '/close-preview') return reply({ openCards: 1, needsYou: 0, liveBoardRuns: 0 })
        if (path === '/close') {
            project.closedAt = new Date().toISOString()
            return reply(project)
        }
        if (path === '/reopen') {
            project.closedAt = null
            return reply(project)
        }
        return route.continue()
    })
    async function check(state) {
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button]')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || box.right <= innerWidth + 1
            })), state)
        if (shots) await page.screenshot({ path: shots + '/board-' + width + '-' + scheme + '-' + state + '.png' })
    }
    await page.goto(origin)
    const session = await page.evaluate(async () => (await fetch('/api/session')).json())
    await openMore(page, keyboard)
    await act('Projects')
    await page.getByText('In flight').waitFor()
    await check('desk')
    await act(project.name)
    pending.resolve()
    await button('Board').waitFor()
    await act('Board')
    await page.getByText('Add work to plan this project.').waitFor()
    await check('empty')
    await act('Details')
    assert.equal(await button('Show optional tools').count(), 0)
    assert.equal(await button('Show project boards').count(), 0)
    await button('Disable board').waitFor()
    await check('details')
    await act('Board')
    await page.getByText('Add work to plan this project.').waitFor()
    await act('Add work')
    await page.getByLabel('Card title', { exact: true }).fill(title)
    await act('Create card')
    await button('P-1 ' + title).waitFor()
    await check('card')
    await act('Details')
    await act('Repositories')
    await page.getByText('No repositories connected.').waitFor()
    await act('Server repositories, sample/installed')
    await check('managed')
    await act('Connect repository')
    await page.getByText('Repository unavailable.').waitFor()
    await check('unavailable')
    await act('Shared account, sample, Sample host')
    await act('Repository, release')
    if (keyboard) await act('Review new pull requests, Sample bot 1844')
    await check('connect')
    await act('Connect repository')
    await act('Link pull request #24 to P-1')
    await page.getByText('Confirmed card P-1').waitFor()
    await check('confirmed')
    await act('Disconnect sample/release')
    await act('Keep repository')
    await act('Disconnect sample/release')
    await act('Disconnect repository')
    await page.getByText('No repositories connected.').waitFor()
    await act('Close repositories')
    assert.equal(connected, false)
    await act('Board')
    await act('P-1 ' + title)
    await act('Move to, Planned')
    await act('Working')
    await check('edit')
    async function refreshesBoard(action) {
        await Promise.all([
            page.waitForResponse(response => response.request().method() === 'GET' &&
                new URL(response.url()).pathname.endsWith(base + '/board')),
            act(action),
        ])
    }
    await refreshesBoard('Save card')
    await button('Save card').waitFor({ state: 'detached' })
    await button('P-1 ' + title).waitFor()
    assert.equal(cards[0].stage, 'working')
    cards[0].stage = 'planned'
    cards[0].botId = botId
    await act('P-1 ' + title)
    await button('Start bot').waitFor()
    await check('dispatch')
    await refreshesBoard('Start bot')
    await button('Start bot').waitFor({ state: 'detached' })
    assert.equal(cards[0].stage, 'working')
    await act('P-1 ' + title)
    await act('Move to, Working')
    await act('Blocked')
    await page.getByLabel('Blocked reason', { exact: true }).fill('Waiting on notes')
    await refreshesBoard('Save card')
    await act('P-1 ' + title)
    await button('Unblock').waitFor()
    await refreshesBoard('Unblock')
    await act('Details')
    await act('Close project')
    await page.getByText('Close “Sample release plan”?').waitFor()
    const confirmClose = page.getByRole('dialog', { name: 'Close “Sample release plan”?' })
        .getByRole('button', { name: 'Close project', exact: true })
    if (keyboard) await confirmClose.press('Enter')
    else await confirmClose.click()
    await page.getByText('This project is closed. The board is read-only.').waitFor()
    await act('Reopen project')
    await button('Close project').waitFor()
    await check('reopened')
    await act('Board')
    if (width < 800) {
        await tap(page.getByRole('button', { name: /^Column, / }))
        await act('Working (1)')
    }
    await act('P-1 ' + title)
    await page.getByLabel('Shared comment', { exact: true }).fill('Keep this draft')
    await act('Close work p-1')
    await page.getByText('Discard your unsaved changes?').waitFor()
    await check('dirty')
    await act('Keep editing')
    await page.getByLabel('Shared comment', { exact: true }).fill('')
    cards[0].stage = 'working'
    cards[0].needsReview = true
    cards[0].reviewUserId = session.userId
    await act('Close work p-1')
    await act('P-1 ' + title)
    await button('Accept review').waitFor()
    await page.getByLabel('Review comment', { exact: true }).fill('Looks ready')
    await refreshesBoard('Accept review')
    await check('reviewed')
    cards[0].needsReview = true
    cards[0].reviewUserId = session.userId
    await act('P-1 ' + title)
    await page.getByLabel('Review comment', { exact: true }).fill('Please revise')
    await act('Move to, Working')
    await act('Complete')
    await page.getByLabel('Completion summary', { exact: true }).fill('Done early')
    await act('Save card')
    await page.getByText('Save or discard your unsaved changes before continuing.').waitFor()
    await act('Keep editing')
    assert.equal(await page.getByLabel('Review comment', { exact: true }).inputValue(), 'Please revise')
    await act('Move to, Complete')
    await act('Working')
    await page.getByLabel('Card title', { exact: true }).fill(title + ' updated')
    await Promise.all([
        page.waitForResponse(response => response.request().method() === 'PUT' &&
            new URL(response.url()).pathname.endsWith(base + '/board/cards/1')),
        act('Save card'),
    ])
    await page.getByRole('button', { name: 'Save card', exact: true, disabled: true }).waitFor()
    await button('Request changes').waitFor()
    assert.equal(await page.getByLabel('Review comment', { exact: true }).inputValue(), 'Please revise')
    await refreshesBoard('Request changes')
    await button('P-1 ' + title + ' updated').waitFor()
    await act('P-1 ' + title + ' updated')
    await act('Drop card')
    await refreshesBoard('Drop card')
    await page.getByText('P-1 ' + title + ' updated').waitFor()
    cards[0].title = title
    await check('dropped')
    if (await button('Show board').count()) await act('Show board')
    await act('Details')
    paused = true
    connected = true
    change.confirmed = false
    change.confirmable = false
    await act('Repositories')
    await page.getByText('Automation is paused.').waitFor()
    assert.equal(await button('Link pull request #24 to P-1').count(), 0)
    await check('paused')
    await act('Enable automation for sample/release')
    await page.getByText('Automation is paused.').waitFor({ state: 'detached' })
    await check('reenabled')
    await act('Close repositories')
    await act('All projects')
    deskNeeds = [{ kind: 'unconfirmed_link', sourceId: change.id, eventId: change.id, projectId: project.id,
        projectName: project.name, title: 'P-1', action: 'Confirm repository link', number: 1 }]
    connected = true
    change.confirmed = false
    change.confirmable = true
    await page.reload()
    await Promise.race([button('All projects').waitFor(), page.getByText('In flight').waitFor()])
    if (await button('All projects').count()) await act('All projects')
    await page.getByText('Confirm repository link').waitFor()
    await act('P-1')
    await button('Close repositories').waitFor()
    await act('Close repositories')
    await button('Repositories').waitFor()
    assert.equal(await button('Close repositories').count(), 0)
    await check('repos-closed')
    cards[0].stage = 'blocked'
    cards[0].blocked = 'Waiting on notes'
    cards[0].resumeStage = 'working'
    cards[0].liveThreadId = randomUUID()
    cards[0].hasLiveRun = true
    deskNeeds = [{ kind: 'blocked_assigned', sourceId: project.id + ':1', projectId: project.id,
        projectName: project.name, title: title, action: 'Unblock or reassign', number: 1,
        threadId: cards[0].liveThreadId, eventId: change.id }]
    await page.reload()
    await Promise.race([button('All projects').waitFor(), page.getByText('In flight').waitFor()])
    if (await button('All projects').count()) await act('All projects')
    await page.getByText('Unblock or reassign').waitFor()
    await act(title)
    await button('Open run').waitFor()
    await button('Review repository links').waitFor()
    await check('secondary')
    await act('Close work p-1')
    await act('Details')
    await act('Board')
    assert.equal(await button('Close work p-1').count(), 0)
    await act('All projects')
    await act('Add capture')
    await page.getByLabel('Capture', { exact: true }).fill('Remember the sample notes')
    await act('Save privately')
    await page.getByText('Remember the sample notes').waitFor()
    await check('needs')
    await act('Remember the sample notes')
    await page.getByLabel('Shared title', { exact: true }).fill('Sample notes')
    await act('File as work')
    await page.getByLabel('Shared description', { exact: true }).waitFor({ state: 'detached' })
    await button('Add capture').waitFor()
    await act(project.name)
    await button('Board').waitFor()
    await act('Details')
    await button('Disable board').waitFor()
    await act('Disable board')
    project.boardEnabled = false
    await button('Enable board').waitFor()
    await check('disabled')
    boardsOff = true
    await page.goto(origin)
    await Promise.race([button('All projects').waitFor({ timeout: 15000 }), button('More').waitFor({ timeout: 15000 })])
    if (await button('All projects').count()) await act('All projects')
    else {
        await openMore(page, keyboard)
        await act('Projects')
    }
    await page.getByText(project.name).waitFor({ timeout: 15000 })
    await check('boards-off')
    assert.deepEqual(errors, [])
}
