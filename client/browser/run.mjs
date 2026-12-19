// Isolated browser rendering proof for the shared App and browser transport.
// Scratch react-native-web stays in a temporary directory. This is not part of
// npm test, npm run check, or a shipping workflow.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const client = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const repository = path.resolve(client, '..')
const require = createRequire(path.join(client, 'package.json'))
const sampleEmail = 'sample.1844@example.test'
const sampleName = 'Sample 1844'
const sampleSpace = 'Sample space 1844'
const sampleBot = 'Sample bot 1844'
const sampleHello = 'Sample 1844 hello'
const sampleReply = 'Sample 1844 reply'
const sampleHistory = 'Sample 1844 earlier message'
const scratchPackages = {
    'react-native-web': '0.21.2',
    'react-dom': '19.3.0',
}

const owned = {
    work: null,
    scratch: null,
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
    owned.scratch = path.join(owned.work, 'scratch')
    const bundle = path.join(owned.work, 'app.js')
    await installScratch(owned.scratch)
    await bundleBrowser(owned.scratch, bundle)
    const password = `Sample-1844-${randomBytes(9).toString('base64url')}`
    const fixture = await sampleServer(password)
    owned.server = fixture.server
    await new Promise((resolve) => fixture.server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${fixture.server.address().port}`
    const pageHtml = html()
    fixture.serve = { html: pageHtml, bundle: await fs.readFile(bundle) }
    const { chromium } = await loadPlaywright()
    owned.browser = await chromium.launch({
        executablePath: await chromiumPath(),
        headless: true,
    })
    const context = await owned.browser.newContext({
        viewport: { width: 1280, height: 800 },
        colorScheme: 'dark',
    })
    const page = await context.newPage()
    const failures = []
    page.on('pageerror', (error) => failures.push(String(error)))
    page.on('response', (response) => {
        if (response.status() >= 400 && response.status() !== 401) {
            failures.push(`${response.status()} ${response.request().method()} ${response.url()}`)
        }
    })
    page.on('console', (message) => {
        if (message.type() !== 'error') return
        const text = message.text()
        // Cold session and rejected sample sign-in both return 401.
        if (text.includes('401')) return
        failures.push(text)
    })
    await page.goto(origin, { waitUntil: 'networkidle' })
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
    await page.getByText(sampleBot).first().waitFor({ timeout: 15000 })
    await page.getByText(sampleHistory).waitFor({ timeout: 15000 })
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
    await page.getByText(sampleReply).waitFor({ timeout: 15000 })
    await page.getByText(sampleHello).waitFor()
    await checkLayouts(page, composer)
    const keyboardMessage = 'Sample 1844 keyboard send'
    await composer.fill(keyboardMessage)
    await composer.press('Control+Enter')
    await page.getByText(keyboardMessage).waitFor({ timeout: 5000 })
    await page.getByText(sampleReply).nth(1).waitFor({ timeout: 5000 })
    await checkNotificationPreference(page)
    assert.equal(failures.length, 0, failures.join('\n'))
    await context.close()
}

// This host has no mobile push registration. Opening Preferences must not offer consent.
async function checkNotificationPreference(page) {
    await page.getByRole('button', { name: 'Settings', exact: true }).click()
    const row = page.getByRole('button', { name: 'Notifications', exact: true })
    await row.press('Enter')
    const dialog = page.getByRole('dialog', { name: 'Notifications' })
    await dialog.getByText('Unavailable in this app').waitFor({ timeout: 5000 })
    assert.equal(await dialog.getByRole('button').count(), 1)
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

async function installScratch(scratch) {
    await fs.mkdir(scratch, { recursive: true })
    await fs.writeFile(
        path.join(scratch, 'package.json'),
        JSON.stringify({ name: 'drover-browser-scratch', private: true }, null, 2),
    )
    const specs = Object.entries(scratchPackages).map(([name, version]) => `${name}@${version}`)
    const installed = spawnSync(
        'npm',
        ['install', '--ignore-scripts', '--no-audit', '--no-fund', '--omit=dev', ...specs],
        { cwd: scratch, encoding: 'utf8' },
    )
    assert.equal(installed.status, 0, installed.stderr || installed.stdout)
    await fs.rm(path.join(scratch, 'node_modules/react'), { recursive: true, force: true })
    await assertScratchLicenses(scratch)
}

async function assertScratchLicenses(scratch) {
    const allowed = new Set(JSON.parse(await fs.readFile(path.join(repository, 'licenses/allowed.json'), 'utf8')))
    const pending = [path.join(scratch, 'node_modules')]
    while (pending.length) {
        const directory = pending.pop()
        let entries = []
        try {
            entries = await fs.readdir(directory, { withFileTypes: true })
        } catch {
            continue
        }
        for (const entry of entries) {
            const next = path.join(directory, entry.name)
            if (entry.isDirectory()) {
                if (entry.name === '.bin') continue
                pending.push(next)
                continue
            }
            if (entry.name !== 'package.json') continue
            const manifest = JSON.parse(await fs.readFile(next, 'utf8'))
            if (!manifest.name) continue
            const license = licenseOf(manifest.license)
            assert.equal(allowed.has(license), true, `Review scratch dependency: ${manifest.name}@${manifest.version} ${license}`)
        }
    }
}

function licenseOf(license) {
    if (typeof license === 'string') return license
    if (license && typeof license === 'object' && typeof license.type === 'string') return license.type
    return ''
}

function bundleBrowser(scratch, out) {
    const { getDefaultConfig } = require('@react-native/metro-config')
    const { runBuild } = require('metro')
    const config = getDefaultConfig(client)
    config.watchFolders = [client, scratch]
    config.maxWorkers = 2
    config.resolver.nodeModulesPaths = [path.join(client, 'node_modules'), path.join(scratch, 'node_modules')]
    const clientReact = path.join(client, 'node_modules/react')
    config.resolver.extraNodeModules = {
        'react-native-web': path.join(scratch, 'node_modules/react-native-web'),
        'react-dom': path.join(scratch, 'node_modules/react-dom'),
        react: clientReact,
    }
    const web = path.join(scratch, 'node_modules/react-native-web/dist/index.js')
    const previous = config.resolver.resolveRequest
    config.resolver.resolveRequest = (context, moduleName, platform) => {
        if (moduleName === 'react-native') return { type: 'sourceFile', filePath: web }
        if (moduleName === 'react' || moduleName.startsWith('react/')) {
            return context.resolveRequest(
                { ...context, originModulePath: path.join(client, 'index.browser.js') },
                moduleName,
                platform,
            )
        }
        if (previous) return previous(context, moduleName, platform)
        return context.resolveRequest(context, moduleName, platform)
    }
    return runBuild(config, {
        entry: 'index.browser.js',
        sourceMap: false,
        dev: false,
        minify: false,
        platform: 'web',
    }).then(async ({ code }) => {
        assert.equal(code.includes('pilotRequest'), false)
        assert.equal(code.includes('NativeModules.Drover'), false)
        assert.equal(/\beval\(/.test(code), false)
        await fs.writeFile(out, code)
    })
}

function html() {
    return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DroverHand sample 1844</title>
<style>html,body,#root{height:100%;margin:0}#root{display:flex;flex-direction:column}#root>div{flex:1;min-height:100%}</style>
</head>
<body>
<div id="root"></div>
<script src="/app.js"></script>
</body>
</html>
`
}

async function sampleServer(password) {
    const spaceId = 'space-sample-1844'
    const botId = 'bot-sample-1844'
    const threadId = 'thread-sample-1844'
    const userId = 'user-sample-1844'
    const antiforgery = randomBytes(24).toString('base64url')
    const sessionCookie = randomBytes(24).toString('base64url')
    const state = {
        signedIn: false,
        messages: [
            message('msg-sample-1844-1', 'assistant', sampleHistory, '2026-12-19T11:00:00Z', 1),
        ],
        runs: new Map(),
    }
    const policy = await contentSecurityPolicy()
    const fixture = { server: null, serve: { html: '', bundle: Buffer.alloc(0) } }
    fixture.server = http.createServer(async (request, response) => {
        response.setHeader('Content-Security-Policy', policy)
        response.setHeader('X-Content-Type-Options', 'nosniff')
        response.setHeader('Cache-Control', 'no-store')
        const url = new URL(request.url ?? '/', 'http://127.0.0.1')
        try {
            if (url.pathname === '/' || url.pathname === '/index.html') {
                response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
                response.end(fixture.serve.html)
                return
            }
            if (url.pathname === '/app.js') {
                response.writeHead(200, { 'Content-Type': 'text/javascript; charset=utf-8' })
                response.end(fixture.serve.bundle)
                return
            }
            if (url.pathname === '/favicon.ico') {
                response.writeHead(204)
                response.end()
                return
            }
            await handleApi(request, response, url, {
                password,
                spaceId,
                botId,
                threadId,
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
    const cookies = parseCookies(request.headers.cookie)
    if (url.pathname === '/api/antiforgery' && request.method === 'GET') {
        response.writeHead(204, {
            'Set-Cookie': `XSRF-TOKEN=${fixture.antiforgery}; Path=/; SameSite=Lax`,
        })
        response.end()
        return
    }
    if (url.pathname === '/api/session' && request.method === 'GET') {
        if (!fixture.state.signedIn || cookies.Session !== fixture.sessionCookie) {
            json(response, 401, { title: 'Sign in to continue.' })
            return
        }
        json(response, 200, sessionBody(fixture))
        return
    }
    if (url.pathname === '/api/sign-in' && request.method === 'POST') {
        requireAntiforgery(request, fixture)
        const body = await readJson(request)
        if (body?.email !== sampleEmail || body?.password !== fixture.password) {
            json(response, 401, { title: 'The email or password is wrong.' })
            return
        }
        fixture.state.signedIn = true
        response.writeHead(200, {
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
        json(response, 200, { themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        return
    }
    if (!fixture.state.signedIn || cookies.Session !== fixture.sessionCookie) {
        json(response, 401, { title: 'Sign in to continue.' })
        return
    }
    const space = `/api/spaces/${fixture.spaceId}`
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

function parseCookies(header) {
    const cookies = {}
    for (const part of String(header ?? '').split(';')) {
        const trimmed = part.trim()
        const eq = trimmed.indexOf('=')
        if (eq <= 0) continue
        cookies[trimmed.slice(0, eq)] = trimmed.slice(eq + 1)
    }
    return cookies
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

async function contentSecurityPolicy() {
    const source = await fs.readFile(path.join(repository, 'src/Drover.Server/Security/SecurityHeaders.cs'), 'utf8')
    const definition = source.match(/private const string ContentSecurityPolicy =([\s\S]*?);\r?\n/)[1]
    return [...definition.matchAll(/"([^"\n]*)"/g)].map((match) => match[1]).join('')
}

async function loadPlaywright() {
    const candidates = [
        process.env.DROVER_PLAYWRIGHT,
        path.join(repository, 'tests/Drover.Presentation.Tests/bin/Release/net11.0/.playwright/package/index.mjs'),
        path.join(repository, 'tests/Drover.Presentation.Tests/bin/Debug/net11.0/.playwright/package/index.mjs'),
        path.join(os.homedir(), '.nuget/packages/microsoft.playwright/1.65.1/.playwright/package/index.mjs'),
    ].filter(Boolean)
    for (const candidate of candidates) {
        try {
            await fs.access(candidate)
            return import(candidate)
        } catch {
            // Try the next existing Playwright runtime from this repository's test tooling.
        }
    }
    throw new Error('Playwright is unavailable. Build Drover.Presentation.Tests or set DROVER_PLAYWRIGHT.')
}

async function chromiumPath() {
    if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE) return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    const cache = path.join(os.homedir(), 'Library/Caches/ms-playwright/chromium-1255')
    const candidates = [
        path.join(cache, 'chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
        path.join(cache, 'chrome-mac/Chromium.app/Contents/MacOS/Chromium'),
    ]
    for (const candidate of candidates) {
        try {
            await fs.access(candidate)
            return candidate
        } catch {
            // Keep looking for the Chromium this Playwright version already installed.
        }
    }
    throw new Error('Chromium is unavailable. Set PLAYWRIGHT_CHROMIUM_EXECUTABLE.')
}

async function cleanup() {
    if (owned.browser) await owned.browser.close().catch(() => {})
    if (owned.server) {
        owned.server.closeAllConnections?.()
        await new Promise((resolve) => owned.server.close(() => resolve()))
    }
    if (owned.work) await fs.rm(owned.work, { recursive: true, force: true })
}
