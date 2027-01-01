// Isolated browser rendering proof for the shared App and browser transport.
// It consumes the opt-in static web build. This is not part of npm test,
// npm run check, or a shipping workflow.
import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { buildStaticWeb } from './build.mjs'
import { sampleShell } from './sampleShell.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'
import { checkFirstRun } from './firstRun.mjs'
import { checkConnectionAccess } from './connectionAccess.mjs'
import { checkToolServers } from './toolServers.mjs'
import { checkPastedToolSignIn } from './pastedToolSignIn.mjs'
import { checkDecisionModel } from './decisionModel.mjs'
import { checkBotDefaults } from './botDefaults.mjs'
import { checkCrewManagement } from './crewManagement.mjs'
import { checkCharacterDesigner } from './characterDesigner.mjs'
import { checkModelManagement } from './modelManagement.mjs'
import { checkRoutineDeliveries } from './routineDeliveries.mjs'
import { checkInitiativeRoutines } from './initiativeRoutines.mjs'
import { checkServiceConnections } from './serviceConnections.mjs'
import { checkSpaceRules } from './spaceRules.mjs'
import { checkProjectRemoval } from './projectRemoval.mjs'
import { checkProjectBoard } from './projectBoard.mjs'
import { checkFileExperience } from './fileExperience.mjs'
import { checkConversationCards } from './conversationCards.mjs'
import { checkLeadIntroduction } from './leadIntroduction.mjs'
import { checkWatchedSources } from './watchedSources.mjs'
import { checkSandboxManagement } from './sandboxManagement.mjs'
import { checkDelegatedWork } from './delegatedWork.mjs'
import { checkRichChat } from './richChat.mjs'
import { checkAccountAccess } from './accountAccess.mjs'
import { checkScreenNavigation } from './screenNavigation.mjs'
import { checkWebInstall } from './webInstall.mjs'
import { checkUnifiedPushPreferences } from './unifiedPushPreferences.mjs'
import { checkWebNotifications } from './webNotifications.mjs'
import { checkAboutPreferences } from './aboutPreferences.mjs'
import { checkWorkspaceSettings } from './workspaceSettings.mjs'
import { checkFileStorage } from './fileStorage.mjs'
import { checkWaitingRuns } from './waiting.mjs'
import { checkSkills } from './skills.mjs'
import { checkFind } from './find.mjs'
import { checkJump } from './jump.mjs'
import { checkSearch } from './search.mjs'
import { checkKnowledge } from './knowledge.mjs'
import { checkMemory } from './memory.mjs'
import { checkDreams } from './dreams.mjs'
import { checkLeadActivity } from './leadActivity.mjs'
import { checkLiveScreen } from './liveScreen.mjs'

const frontOffice = process.argv.includes('--front-office')
const speechProof = process.argv.includes('--speech')
const sampleEmail = 'sample.1844@example.test'
const sampleName = 'Sample 1844'
const sampleSpace = 'Sample space 1844'
const sampleBot = 'Sample bot 1844'
const sampleHello = 'Sample 1844 hello'
const sampleReply = 'Sample 1844 reply'
const sampleHistory = 'Sample 1844 earlier message'

const owned = {
    work: null,
    server: null,
    browser: null,
}

try {
    await main()
    console.log('Browser rendering proof passed.')
} catch (error) {
    console.error(error instanceof Error ? error.stack ?? error.message : error)
    process.exitCode = 1
} finally {
    await cleanup()
}

async function main() {
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1844-browser-'))
    const built = await buildStaticWeb({ out: owned.work })
    const password = `Sample-1844-${randomBytes(9).toString('base64url')}`
    const fixture = await sampleServer(password)
    owned.server = fixture.server
    await new Promise((resolve) => fixture.server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${fixture.server.address().port}`
    fixture.serve = await sampleShell(built.out)
    const { chromium } = await loadPlaywright()
    owned.browser = await chromium.launch({
        executablePath: await chromiumPath(),
        headless: true,
        args: speechProof ? ['--use-fake-device-for-media-stream', '--mute-audio'] : [],
    })
    if (process.argv.includes('--first-run')) return checkSetup(origin, fixture, password)
    const context = await owned.browser.newContext({
        viewport: { width: 1280, height: 800 },
        colorScheme: 'dark',
    })
    const page = await context.newPage()
    const failures = []
    page.on('pageerror', (error) => failures.push(String(error)))
    page.on('response', (response) => {
        // A closed server answers the setup probe with 404.
        if (response.url() === origin + '/api/setup' && response.status() === 404 &&
            response.request().method() === 'GET') return
        // Only the server owner has memory models. This sample person is not that one.
        if (response.url() === origin + '/api/memory-models' && response.status() === 404) return
        if (speechProof && response.url().includes('/voice/') && [400, 502].includes(response.status())) return
        if (speechProof && response.url().endsWith('/voice/speak') && response.status() === 402) return
        if (response.status() >= 400 && response.status() !== 401) {
            failures.push(`${response.status()} ${response.request().method()} ${response.url()}`)
        }
    })
    page.on('console', (message) => {
        if (message.type() !== 'error') return
        const text = message.text()
        // Cold session and rejected sample sign-in both return 401.
        if (text.includes('401')) return
        if (message.location().url === origin + '/api/setup' && text.includes('404')) return
        if (message.location().url === origin + '/api/memory-models' && text.includes('404')) return
        if (speechProof && message.location().url.includes('/voice/') && /400|502/.test(text)) return
        if (speechProof && message.location().url.endsWith('/voice/speak') && text.includes('402')) return
        failures.push(text)
    })
    await page.goto(origin, { waitUntil: 'networkidle' })
    await page.waitForFunction(() => navigator.serviceWorker.controller?.state === 'activated', null, { timeout: 10000 })
    const cached = await page.evaluate(async () => {
        const names = (await caches.keys()).filter(name => name.startsWith('drover-shell-'))
        const shell = await caches.open(names[0])
        return (await shell.keys()).map(request => new URL(request.url).pathname).sort()
    })
    assert.deepEqual(cached, ['/', ...Object.keys(built.manifest.files)
        .filter(name => name !== 'service-worker.js').map(name => '/' + name)].sort())
    await page.getByLabel('Email address').waitFor({ timeout: 15000 })
    assert.equal(await page.getByRole('button', { name: 'Sign in' }).count(), 1)
    assert.equal(await page.getByLabel('Password').count(), 1)
    assert.equal(await page.getByText(origin).count() > 0, true)
    await checkLayouts(page, page.getByLabel('Email address'))
    await page.getByLabel('Email address').click()
    await page.keyboard.type(sampleEmail)
    await page.keyboard.press('Tab')
    await page.keyboard.type(password + '-rejected')
    const signIn = page.getByRole('button', { name: 'Sign in' })
    await checkTypingSpace(page, page.getByLabel('Password'), signIn, 375)
    await signIn.click()
    await page.getByRole('alert').getByText('The email or password is wrong.').waitFor({ timeout: 5000 })
    await page.getByLabel('Password').focus()
    await page.keyboard.type(password)
    await checkTypingSpace(page, page.getByLabel('Password'), signIn, 240)
    await page.setViewportSize({ width: 1280, height: 800 })
    await signIn.press('Enter')
    const later = page.getByRole('button', { name: 'Maybe later', exact: true })
    await later.press('Enter', { timeout: 15000 })
    assert.equal(await page.evaluate(() => Notification.permission), 'default')
    await page.getByText(sampleBot).first().waitFor({ timeout: 15000 })
    // Inbox excerpts can contain the same words. Require the actual message.
    const transcript = page.getByTestId('chat-history')
    await transcript.getByText(sampleHistory).waitFor({ timeout: 15000 })
    await checkAboutPreferences(owned.browser, origin, await context.storageState(), built.out)
    if (speechProof) {
        const { checkChatSpeech } = await import('./chatSpeech.mjs')
        await checkChatSpeech(page, origin)
        assert.deepEqual(failures, [])
        return
    }
    const composer = page.getByLabel(`Message ${sampleBot}`)
    await composer.waitFor()
    await composer.fill(sampleHello)
    const send = page.getByRole('button', { name: 'Send' })
    await checkTypingSpace(page, composer, send, 375)
    const title = page.getByText(sampleBot, { exact: true }).first()
    assert.ok(
        await title.evaluate((node) => node.scrollWidth <= node.clientWidth && node.scrollHeight <= node.clientHeight),
        'The sample bot name must fit in the narrow chat header.',
    )
    await send.click()
    await later.click({ timeout: 15000 })
    assert.equal(await page.evaluate(() => localStorage.getItem('drover.notificationOffer')), 'dismissed')
    assert.equal(await page.evaluate(() => Notification.permission), 'default')
    await transcript.getByText(sampleReply).waitFor({ timeout: 15000 })
    await transcript.getByText(sampleHello).waitFor()
    await checkLayouts(page, composer)
    const keyboardMessage = 'Sample 1844 keyboard send'
    await composer.fill(keyboardMessage)
    await composer.press('Control+Enter')
    await transcript.getByText(keyboardMessage).waitFor({ timeout: 5000 })
    await transcript.getByText(sampleReply).nth(1).waitFor({ timeout: 5000 })
    // The live reply shows its words before the finished one has actions, so name the fifth message.
    const actions = page.getByRole('button', { name: 'Message actions, reply 5', exact: true })
    const close = page.getByRole('button', { name: 'Close message' })
    await actions.press('Shift+F10')
    await close.waitFor({ timeout: 5000 })
    assert.ok(await close.evaluate(node => node === document.activeElement))
    await page.keyboard.press('Escape')
    await actions.waitFor()
    assert.ok(await actions.evaluate(node => node === document.activeElement))
    await actions.click({ button: 'right' })
    await close.click({ timeout: 5000 })
    await checkNotificationPreference(page)
    await checkWorkspaceSettings(owned.browser, origin, await context.storageState())
    await checkFileStorage(owned.browser, built.out)
    await checkWaitingRuns(page)
    await checkSkills(owned.browser, built.out)
    await checkFind(owned.browser, built.out)
    await checkJump(owned.browser, built.out)
    await checkSearch(owned.browser, built.out)
    await checkKnowledge(owned.browser, built.out)
    await checkMemory(owned.browser, built.out)
    await checkDreams(owned.browser, built.out)
    await checkLeadActivity(owned.browser, built.out)
    await checkLiveScreen(owned.browser, built.out)
    await checkDecisionModel(context, origin, checkLayouts)
    await checkModelManagement(context, origin, checkLayouts)
    await checkToolServers(context, origin, checkLayouts)
    await checkPastedToolSignIn(owned.browser, origin, await context.storageState(), checkLayouts)
    await checkConnectionAccess(context, origin, checkLayouts)
    await checkBotDefaults(owned.browser, origin, await context.storageState())
    await checkCrewManagement(owned.browser, origin, await context.storageState())
    await checkCharacterDesigner(owned.browser, origin, await context.storageState(), frontOffice)
    await checkSpaceRules(context, origin, checkLayouts)
    await checkInitiativeRoutines(owned.browser, origin, await context.storageState())
    await checkRoutineDeliveries(owned.browser, built.out)
    await checkServiceConnections(context, origin, checkLayouts)
    await checkProjectRemoval(owned.browser, origin, await context.storageState())
    await checkProjectBoard(owned.browser, origin, await context.storageState(), process.env.DROVER_PROOF_DIR)
    await checkFileExperience(owned.browser, origin, await context.storageState())
    await checkConversationCards(owned.browser, origin, await context.storageState())
    await checkLeadIntroduction(owned.browser, origin, await context.storageState())
    await checkWatchedSources(owned.browser, origin, await context.storageState())
    await checkSandboxManagement(owned.browser, origin, await context.storageState())
    const shots = process.env.DROVER_PROOF_DIR
    await checkRichChat(owned.browser, origin, await context.storageState(), shots
        ? (page, name) => page.screenshot({ path: path.join(shots, 'rich-' + name + '.png') })
        : undefined)
    await checkDelegatedWork(owned.browser, built.out)
    await checkAccountAccess(owned.browser, origin)
    await checkScreenNavigation(owned.browser, built.out)
    await checkWebInstall(owned.browser, built.out)
    await checkWebNotifications(owned.browser, built.out)
    await checkUnifiedPushPreferences(owned.browser, built.out)
    assert.equal(failures.length, 0, failures.join('\n'))
    await context.close()

    await checkSetup(origin, fixture, password)
}

async function checkSetup(origin, fixture, password) {
    fixture.state.signedIn = false
    fixture.state.messages = []
    fixture.state.spaceId = randomUUID()
    fixture.state.botId = randomUUID()
    fixture.state.threadId = randomUUID()
    fixture.state.setupCode = randomBytes(12).toString('hex')
    await checkFirstRun(owned.browser, origin, { checkLayouts, checkTypingSpace }, {
        sampleName, sampleEmail, sampleBot, sampleReply, password, setupCode: fixture.state.setupCode, botId: fixture.state.botId,
    })
}

// This host has no mobile push registration. Opening Preferences must not offer consent.
async function checkNotificationPreference(page) {
    await page.getByRole('button', { name: 'Settings', exact: true }).click()
    const row = page.getByRole('button', { name: 'Notifications', exact: true })
    await row.press('Enter')
    const dialog = page.getByRole('dialog', { name: 'Notifications' })
    await dialog.getByText('Off in this browser').waitFor({ timeout: 5000 })
    await dialog.getByRole('button', { name: 'Turn on notifications' }).waitFor()
    assert.equal(await page.evaluate(() => Notification.permission), 'default')
    await dialog.getByRole('button', { name: 'Close notifications' }).waitFor()
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.ok(await row.evaluate(node => node === document.activeElement))
}

// Check before clicking. Playwright would otherwise scroll a covered action into view.
async function checkTypingSpace(page, field, button, height) {
    await page.setViewportSize({ width: 360, height })
    await page.waitForFunction(
        ({ input, target }) => {
            const box = target.getBoundingClientRect()
            const center = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
            const editor = input.getBoundingClientRect()
            return (
                document.activeElement === input &&
                editor.top >= 0 && editor.bottom <= window.innerHeight &&
                box.width >= 44 && box.height >= 44 &&
                box.bottom <= window.innerHeight - 12 &&
                target.contains(center)
            )
        },
        { input: await field.elementHandle(), target: await button.elementHandle() },
        { timeout: 5000 },
    )
}

async function checkLayouts(page, field) {
    for (const width of [360, 1280]) {
        await page.setViewportSize({ width, height: 800 })
        for (const colorScheme of ['light', 'dark']) {
            const before = await field.evaluate((node) => getComputedStyle(node).color)
            await page.emulateMedia({ colorScheme })
            await page.waitForFunction(({ node, before }) => getComputedStyle(node).color !== before,
                { node: await field.elementHandle(), before }, { timeout: 5000 })
            await field.waitFor({ state: 'visible' })
            assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), true)
        }
    }
}

async function sampleServer(password) {
    const userId = 'user-sample-1844'
    const antiforgery = randomBytes(24).toString('base64url')
    const sessionCookie = randomBytes(24).toString('base64url')
    const state = {
        spaceId: 'space-sample-1844',
        botId: 'bot-sample-1844',
        threadId: 'thread-sample-1844',
        signedIn: false,
        messages: [
            message('msg-sample-1844-1', 'assistant', sampleHistory, '2026-12-19T11:00:00Z', 1),
        ],
        runs: new Map(),
    }
    const policy = await contentSecurityPolicy()
    const fixture = { state, server: null, serve: null }
    fixture.server = http.createServer(async (request, response) => {
        response.setHeader('Content-Security-Policy', policy)
        response.setHeader('X-Content-Type-Options', 'nosniff')
        response.setHeader('Cache-Control', 'no-store')
        const url = new URL(request.url ?? '/', 'http://127.0.0.1')
        try {
            if (fixture.serve(request, response, url.pathname)) return
            await handleApi(request, response, url, {
                password,
                spaceId: state.spaceId,
                botId: state.botId,
                threadId: state.threadId,
                userId,
                antiforgery,
                sessionCookie,
                state,
            })
        } catch (error) {
            if (!response.headersSent) response.writeHead(500, { 'Content-Type': 'text/plain' })
            response.end(error instanceof Error ? error.message : 'error')
        }
    })
    return fixture
}

async function handleApi(request, response, url, fixture) {
    const sessionCookie = readSessionCookie(request.headers.cookie)
    if (url.pathname === '/api/antiforgery' && request.method === 'GET') {
        response.writeHead(204, {
            'Set-Cookie': `XSRF-TOKEN=${fixture.antiforgery}; Path=/; SameSite=Lax`,
        })
        response.end()
        return
    }
    if (url.pathname === '/api/session' && request.method === 'GET') {
        if (!fixture.state.signedIn || sessionCookie !== fixture.sessionCookie) {
            json(response, 401, { title: 'Sign in to continue.' })
            return
        }
        json(response, 200, sessionBody(fixture))
        return
    }
    if (url.pathname === '/api/register' && request.method === 'GET') {
        return json(response, 200, { termsVersion: 'sample' })
    }
    const setup = url.pathname === '/api/setup'
    if (setup && !fixture.state.setupCode) return json(response, 404, {})
    if (setup && request.method === 'GET') return json(response, 200, { requiresCode: true })
    if ((setup || url.pathname === '/api/sign-in') && request.method === 'POST') {
        requireAntiforgery(request, fixture)
        const body = await readJson(request)
        if (setup && (body.setupCode !== fixture.state.setupCode || body.displayName !== sampleName)) {
            return json(response, 403, { title: 'Check the setup code.' })
        }
        if (body?.email !== sampleEmail || body?.password !== fixture.password) {
            json(response, 401, { title: 'The email or password is wrong.' })
            return
        }
        fixture.state.signedIn = true
        fixture.state.setupCode = null
        response.writeHead(setup ? 201 : 200, {
            'Content-Type': 'application/json',
            'Set-Cookie': [
                `Session=${fixture.sessionCookie}; Path=/; SameSite=Lax`,
                `XSRF-TOKEN=${fixture.antiforgery}; Path=/; SameSite=Lax`,
            ],
        })
        response.end(JSON.stringify(sessionBody(fixture)))
        return
    }
    if (url.pathname === '/api/account/appearance' && request.method === 'GET') {
        const themeId = frontOffice ? 'front-office' : 'daybreak'
        json(response, 200, { themeId, mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        return
    }
    if (!fixture.state.signedIn || sessionCookie !== fixture.sessionCookie) {
        json(response, 401, { title: 'Sign in to continue.' })
        return
    }
    if (url.pathname === '/api/push/key') {
        return json(response, 200, { publicKey: randomBytes(65).toString('base64url'), problem: null })
    }
    const space = `/api/spaces/${fixture.spaceId}`
    if (url.pathname === `${space}/themes`) return json(response, 200, [])
    if (url.pathname === `${space}/voice/options`) {
        const empty = { sources: [] }
        return json(response, 200, { listen: empty, speak: empty, live: empty, limits: {} })
    }
    if (url.pathname === `${space}/bots` && request.method === 'GET') {
        json(response, 200, [
            {
                id: fixture.botId,
                name: sampleBot,
                handle: 'sample-bot-1844',
                status: 'ready',
                model: 'sample-1844',
            },
        ])
        return
    }
    if (url.pathname === `${space}/threads` && request.method === 'GET') {
        json(response, 200, [threadBody(fixture)])
        return
    }
    if (url.pathname === `${space}/bots/${fixture.botId}/main-thread` && request.method === 'PUT') {
        requireAntiforgery(request, fixture)
        json(response, 200, threadBody(fixture))
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}` && request.method === 'GET') {
        json(response, 200, threadBody(fixture))
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}/messages/page` && request.method === 'GET') {
        json(response, 200, { messages: fixture.state.messages, hasEarlier: false })
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}/messages` && request.method === 'POST') {
        requireAntiforgery(request, fixture)
        const body = await readJson(request)
        const text = typeof body?.text === 'string' ? body.text : ''
        const runId = `run-sample-1844-${fixture.state.runs.size + 1}`
        const sent = message(
            `msg-sample-1844-${fixture.state.messages.length + 1}`,
            'user',
            text,
            new Date().toISOString(),
            fixture.state.messages.length + 1,
        )
        fixture.state.messages.push(sent)
        fixture.state.runs.set(runId, { status: 'running', lastEventSeq: 0 })
        json(response, 200, { message: sent, run: { id: runId } })
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}/seen` && request.method === 'PUT') {
        requireAntiforgery(request, fixture)
        response.writeHead(204)
        response.end()
        return
    }
    const runEvents = url.pathname.match(new RegExp(`^${space}/runs/([^/]+)/events$`))
    if (runEvents && request.method === 'GET') {
        const runId = decodeURIComponent(runEvents[1])
        const reply = message(
            `msg-sample-1844-${fixture.state.messages.length + 1}`,
            'assistant',
            sampleReply,
            new Date().toISOString(),
            fixture.state.messages.length + 1,
        )
        fixture.state.messages.push(reply)
        fixture.state.runs.set(runId, { status: 'completed', lastEventSeq: 3 })
        response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
        response.write(eventFrame(1, runId, 'run.started', { status: 'running' }))
        response.write(eventFrame(2, runId, 'message.delta', { kind: 'text', text: sampleReply, messageId: reply.id }))
        response.write(eventFrame(3, runId, 'run.completed', { status: 'completed' }))
        response.end()
        return
    }
    const runRead = url.pathname.match(new RegExp(`^${space}/runs/([^/]+)$`))
    if (runRead && request.method === 'GET') {
        const run = fixture.state.runs.get(decodeURIComponent(runRead[1])) ?? { status: 'completed', lastEventSeq: 3 }
        json(response, 200, run)
        return
    }
    if (url.pathname === `${space}/stream` && request.method === 'GET') {
        response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
        response.write(': sample 1844 stream\n\n')
        request.on('close', () => response.end())
        return
    }
    json(response, 404, { title: `No sample route for ${request.method} ${url.pathname}` })
}

function sessionBody(fixture) {
    return {
        userId: fixture.userId,
        email: sampleEmail,
        displayName: sampleName,
        sessionOnly: false,
        spaces: [{ id: fixture.spaceId, kind: 'team', name: sampleSpace, slug: 'sample-1844', role: 'owner' }],
    }
}

function threadBody(fixture) {
    return {
        id: fixture.threadId,
        botId: fixture.botId,
        isMain: true,
        isShared: false,
        lastActivityAt: '2026-12-19T11:00:00Z',
        title: sampleBot,
    }
}

function message(id, role, text, createdAt, position) {
    return {
        id,
        role,
        createdAt,
        position,
        authorUserId: role === 'user' ? 'user-sample-1844' : undefined,
        parts: [{ kind: 'text', text }],
    }
}

function eventFrame(seq, runId, type, data) {
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify({ seq, runId, type, data: JSON.stringify(data) })}\n\n`
}

function requireAntiforgery(request, fixture) {
    if (request.headers['x-xsrf-token'] !== fixture.antiforgery) {
        const error = new Error('The request token is missing.')
        error.status = 400
        throw error
    }
}

function readSessionCookie(header) {
    let session
    for (const part of String(header ?? '').split(';')) {
        const trimmed = part.trim()
        const eq = trimmed.indexOf('=')
        if (eq > 0 && trimmed.slice(0, eq) === 'Session') session = trimmed.slice(eq + 1)
    }
    return session
}

function readJson(request) {
    return new Promise((resolve, reject) => {
        const chunks = []
        request.on('data', (chunk) => chunks.push(chunk))
        request.on('end', () => {
            const text = Buffer.concat(chunks).toString('utf8')
            resolve(text ? JSON.parse(text) : undefined)
        })
        request.on('error', reject)
    })
}

function json(response, status, body) {
    response.writeHead(status, { 'Content-Type': 'application/json' })
    response.end(JSON.stringify(body))
}

async function cleanup() {
    if (owned.browser) await owned.browser.close().catch(() => {})
    if (owned.server) {
        owned.server.closeAllConnections?.()
        await new Promise((resolve) => owned.server.close(() => resolve()))
    }
    if (owned.work) await fs.rm(owned.work, { recursive: true, force: true })
}
