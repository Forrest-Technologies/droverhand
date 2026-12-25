// Opt-in real Chromium browser smoke for the React web build served by a disposable
// Python API with disposable isolated loopback PostgreSQL, one worker, and the loopback
// sample model. This is not part of npm test, npm run check, or a shipping workflow.
import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { createApiTransport } from '../src/actions.ts'
import { memoryStore } from '../src/session.ts'
import { sampleModelId, sampleReply, startSampleModel } from '../integration/model.mjs'
import {
    databaseSettings,
    postgresImage,
    python,
    servingSettings,
    writeKeys,
} from '../integration/python-server.mjs'
import { buildStaticWeb, repository } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright, openMore } from './playwright.mjs'

const sampleEmail = 'sample.browser@example.test'
const sampleName = 'Sample Browser'
const sampleBot = 'Sample bot browser'
const sampleHello = 'Sample browser hello'
const sampleProject = 'Sample browser project'
const sampleUploadName = 'sample-browser-note.txt'
const sampleUploadBody = 'Sample browser project file uploaded over HTTP/1.1.\n'

const owned = {
    work: null,
    browser: null,
    model: null,
    processes: [],
    containers: [],
    volumes: [],
    starting: [],
    builtImage: null,
}

const evidence = []
const matrix = []
let cleaning = null

for (const signal of ['SIGINT', 'SIGTERM']) {
    process.once(signal, () => {
        void cleanup().finally(() => process.exit(1))
    })
}

try {
    await main()
    console.log('Real Chromium Python browser smoke passed.')
    printMatrix()
    for (const line of evidence) console.log(`- ${line}`)
} catch (error) {
    console.error(error instanceof Error ? error.stack ?? error.message : error)
    printMatrix()
    process.exitCode = 1
} finally {
    await cleanup()
}

async function main() {
    const runId = randomBytes(6).toString('hex')
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-browser-smoke-'))
    const webDir = path.join(owned.work, 'web')
    const built = await buildStaticWeb({ out: webDir })
    evidence.push(`built React static web bundle (${built.manifest.workers} Metro worker, app.js sha256 ${built.manifest.files['app.js'].slice(0, 12)})`)

    const expectedCsp = await contentSecurityPolicy(repository)
    const runtime = await resolvePythonRuntime()
    owned.model = await startSampleModel()

    const serverPort = await freePort()
    const origin = `http://127.0.0.1:${serverPort}`
    const samplePassword = `Sample-Browser-${secret()}`
    const passwords = { superuser: secret(), owner: secret(), app: secret() }
    const serverLog = path.join(owned.work, 'server.log')
    const workerLog = path.join(owned.work, 'worker.log')

    let server
    let worker
    let modelBaseUrl

    if (runtime.mode === 'host') {
        const pgPort = await freePort()
        const keys = path.join(owned.work, 'keys')
        const files = path.join(owned.work, 'files')
        await fs.mkdir(files, { mode: 0o700 })
        await writeKeys(keys)

        await startPostgres(runId, { pgPort, password: passwords.superuser })
        const init = startHostProcess(
            runtime.python,
            ['--initialize-database'],
            databaseSettings({ port: pgPort, passwords }),
            path.join(owned.work, 'initialize.log'),
        )
        await waitExit(init, 120_000)
        check(init.exitCode === 0, 'database initialized', 0, init.exitCode)

        const apiEnv = servingSettings({
            pgPort,
            appPassword: passwords.app,
            serverPort,
            keys,
            files,
            webRoot: built.out,
        })
        const workerEnv = servingSettings({
            pgPort,
            appPassword: passwords.app,
            serverPort,
            keys,
            files,
        })
        server = startHostProcess(runtime.python, [], apiEnv, serverLog)
        await waitForReady(origin, server)
        worker = startHostProcess(runtime.python, ['--worker'], workerEnv, workerLog)
        modelBaseUrl = owned.model.baseUrl
        evidence.push('started disposable host Python API (serving static web) and 1 worker against loopback PostgreSQL')
    } else {
        const image = await ensureServerImage(runId)
        const pgContainer = await startPostgres(runId, { serverPort, password: passwords.superuser })
        const keysVolume = `drover-browser-keys-${runId}`
        const filesVolume = `drover-browser-files-${runId}`
        owned.volumes.push(keysVolume, filesVolume)
        await initDockerVolumes(image, keysVolume, filesVolume)

        const initEnvFile = await writeEnvFile(
            path.join(owned.work, 'init.env'),
            databaseSettings({ port: 5432, passwords }),
        )
        const initName = `drover-browser-init-${runId}`
        const init = startDockerProcess(
            initName,
            [
                '--network',
                `container:${pgContainer}`,
                '--env-file',
                initEnvFile,
                image,
                '--initialize-database',
            ],
            path.join(owned.work, 'initialize.log'),
        )
        await waitExit(init, 120_000)
        await fs.rm(initEnvFile, { force: true })
        check(init.exitCode === 0, 'database initialized', 0, init.exitCode)

        const apiEnvFile = await writeEnvFile(
            path.join(owned.work, 'api.env'),
            servingSettings({
                pgPort: 5432,
                appPassword: passwords.app,
                serverPort,
                keys: '/run/keys',
                files: '/var/lib/drover/files',
                webRoot: '/app/web',
                bind: '0.0.0.0',
            }),
        )
        const workerEnvFile = await writeEnvFile(
            path.join(owned.work, 'worker.env'),
            servingSettings({
                pgPort: 5432,
                appPassword: passwords.app,
                serverPort,
                keys: '/run/keys',
                files: '/var/lib/drover/files',
                bind: '0.0.0.0',
            }),
        )

        server = startDockerProcess(
            `drover-browser-api-${runId}`,
            [
                '--network',
                `container:${pgContainer}`,
                '--env-file',
                apiEnvFile,
                '-v',
                `${keysVolume}:/run/keys:ro`,
                '-v',
                `${filesVolume}:/var/lib/drover/files`,
                '-v',
                `${built.out}:/app/web:ro`,
                image,
            ],
            serverLog,
        )
        await waitForReady(origin, server)
        worker = startDockerProcess(
            `drover-browser-worker-${runId}`,
            [
                '--network',
                `container:${pgContainer}`,
                '--env-file',
                workerEnvFile,
                '-v',
                `${keysVolume}:/run/keys:ro`,
                '-v',
                `${filesVolume}:/var/lib/drover/files`,
                image,
                '--worker',
            ],
            workerLog,
        )
        const modelPort = new URL(owned.model.origin).port
        modelBaseUrl = `http://host.docker.internal:${modelPort}/v1`
        evidence.push('started disposable containerized Python API (serving static web) and 1 worker sharing isolated loopback PostgreSQL')
    }

    const setupCode = await waitForSetupCode(serverLog)
    await bootstrapSpace({ origin, setupCode, password: samplePassword, modelBaseUrl })

    await driveChromium({
        origin,
        password: samplePassword,
        expectedCsp,
        workDir: owned.work,
    })

    check(!stopped(server) && !stopped(worker), 'Python API and worker stayed running', true)
    evidence.push('confirmed disposable Python API and single worker stayed healthy throughout the browser smoke')
}

async function bootstrapSpace({ origin, setupCode, password, modelBaseUrl }) {
    const request = createApiTransport({ mode: 'device', store: memoryStore() })
    const person = await request('createFirstAccount', {
        server: origin,
        email: sampleEmail,
        displayName: sampleName,
        password,
        setupCode,
    })
    check(person.account === sampleEmail, 'bootstrapped first account', sampleEmail, person.account)
    const space = person.spaces[0]?.id
    check(Boolean(space), 'bootstrapped space id', 'uuid')
    const scope = { account: person.account, space }

    const connection = await request('createModelConnection', {
        ...scope,
        name: 'Sample browser model',
        kind: 'openai_compatible',
        baseUrl: modelBaseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    const tested = await request('testModelConnection', { ...scope, connection: connection.id })
    check(tested.succeeded === true, 'tested loopback sample model connection', true, tested.succeeded)
    const refreshed = await request('fetchCatalog', { ...scope, connection: connection.id })
    check(refreshed.succeeded === true, 'refreshed loopback model catalog', true, refreshed.succeeded)

    const made = await request('makeBot', {
        ...scope,
        key: await request('newBot', scope),
        name: sampleBot,
        connection: connection.id,
        model: sampleModelId,
        instructions: 'Reply with the sample text only.',
    })
    check(made.summary?.name === sampleBot, 'created sample bot', sampleBot, made.summary?.name)
    await request('logout', scope)
    evidence.push(`bootstrapped ${sampleEmail}, loopback model connection, and ${sampleBot} through shared API transport`)
}

async function driveChromium({ origin, password, expectedCsp, workDir }) {
    const { chromium } = await loadPlaywright()
    owned.browser = await chromium.launch({
        executablePath: await chromiumPath(),
        headless: true,
    })
    const context = await owned.browser.newContext({
        viewport: { width: 1280, height: 800 },
        colorScheme: 'dark',
        acceptDownloads: true,
    })
    const page = await context.newPage()

    const failures = []
    const apiRequests = []
    const seenAssets = new Map()
    const runStreams = []
    const projectUploads = []
    const closedSetup = new Set()
    const closedRegistration = new Set()
    let allowSignIn401 = false
    let allowSession401 = true
    let reloading = false

    page.on('pageerror', (error) => failures.push(`pageerror: ${String(error)}`))
    page.on('requestfailed', (req) => {
        const url = new URL(req.url())
        if (url.origin !== origin) return
        const reason = req.failure()?.errorText ?? 'unknown'
        // Ignore SSE stream aborts, reload-aborted requests, and the empty-body 404 on
        // GET /api/account/appearance for a fresh account with no saved appearance.
        if (
            reason === 'net::ERR_ABORTED' &&
            (reloading ||
                url.pathname.endsWith('/stream') ||
                url.pathname.endsWith('/events') ||
                closedSetup.has(req) ||
                closedRegistration.has(req) ||
                (req.method() === 'GET' && url.pathname === '/api/account/appearance'))
        ) {
            return
        }
        failures.push(`requestfailed: ${req.method()} ${url.pathname} (${reason})`)
    })
    page.on('console', (message) => {
        if (message.type() !== 'error') return
        const text = message.text()
        // Unauthenticated cold/signed-out /api/session and rejected sign-in return 401;
        // a brand-new account with no saved appearance returns 404 on GET /api/account/appearance.
        if (text.includes('401') || text.includes('status of 404')) return
        failures.push(`console.error: ${text}`)
    })
    page.on('request', (req) => {
        const url = new URL(req.url())
        if (url.origin !== origin) {
            failures.push(`unexpected foreign request: ${req.method()} ${url.origin}${url.pathname}`)
            return
        }
        if (url.pathname.startsWith('/api/')) {
            const xsrf = req.headers()['x-xsrf-token']
            apiRequests.push({
                method: req.method(),
                path: url.pathname,
                xsrfHash: xsrf ? sha256(xsrf) : null,
                hasAuthorization: Boolean(req.headers().authorization),
            })
        }
    })
    page.on('response', (res) => {
        const url = new URL(res.url())
        if (url.origin !== origin) return
        if (url.pathname === '/' || url.pathname === '/app.js') {
            seenAssets.set(url.pathname, {
                status: res.status(),
                headers: res.headers(),
            })
        }
        if (/^\/api\/spaces\/[^/]+\/runs\/[^/]+\/events$/.test(url.pathname)) {
            runStreams.push({
                status: res.status(),
                contentType: res.headers()['content-type'] ?? '',
            })
        }
        if (
            res.request().method() === 'POST' &&
            /^\/api\/spaces\/[^/]+\/projects\/[^/]+\/files$/.test(url.pathname)
        ) {
            const reqHeaders = res.request().headers()
            projectUploads.push({
                status: res.status(),
                name: url.searchParams.get('name') ?? '',
                contentType: reqHeaders['content-type'] ?? '',
                location: res.headers().location ?? '',
                hasXsrf: Boolean(reqHeaders['x-xsrf-token']),
                hasAuthorization: Boolean(reqHeaders.authorization),
            })
        }
        if (res.status() >= 400) {
            if (res.status() === 404 && res.request().method() === 'GET' && url.pathname === '/api/register') {
                closedRegistration.add(res.request())
                return
            }
            // Bootstrap has already created the owner. Closed setup returns an empty 404,
            // which Chromium can also report as an aborted body read.
            if (res.status() === 404 && res.request().method() === 'GET' && url.pathname === '/api/setup') {
                closedSetup.add(res.request())
                return
            }
            const expected =
                (res.status() === 401 && allowSession401 && url.pathname === '/api/session') ||
                (res.status() === 401 && allowSignIn401 && url.pathname === '/api/sign-in') ||
                (res.status() === 404 && res.request().method() === 'GET' && url.pathname === '/api/account/appearance')
            if (!expected) {
                failures.push(`${res.status()} ${res.request().method()} ${url.pathname}`)
            }
        }
    })

    // 1. Load static React build directly from Python API and assert real CSP + security headers.
    const landing = await page.goto(origin, { waitUntil: 'networkidle' })
    check(landing?.status() === 200, 'Python API served index.html', 200, landing?.status())
    const rootAsset = seenAssets.get('/')
    const bundleAsset = seenAssets.get('/app.js')
    check(Boolean(rootAsset), 'recorded root document response', true)
    check(bundleAsset?.status === 200, 'Python API served /app.js', 200, bundleAsset?.status)
    check(
        (bundleAsset?.headers['content-type'] ?? '').includes('javascript'),
        '/app.js served with JavaScript content-type',
        true,
    )
    for (const [assetPath, asset] of [
        ['/', rootAsset],
        ['/app.js', bundleAsset],
    ]) {
        check(
            asset.headers['content-security-policy'] === expectedCsp,
            `${assetPath} Content-Security-Policy matches backend/drover/http.py`,
            true,
        )
        check(
            asset.headers['x-content-type-options'] === 'nosniff',
            `${assetPath} X-Content-Type-Options is nosniff`,
            true,
        )
        check(
            asset.headers['referrer-policy'] === 'no-referrer',
            `${assetPath} Referrer-Policy is no-referrer`,
            true,
        )
        check(
            asset.headers['x-frame-options'] === 'DENY',
            `${assetPath} X-Frame-Options is DENY`,
            true,
        )
        check(
            asset.headers['cache-control'] === 'no-cache, no-store',
            `${assetPath} Cache-Control is no-cache, no-store`,
            true,
        )
    }
    evidence.push('verified Python API served React / and /app.js under backend/drover/http.py CSP and security headers')

    // 2. Cold login screen, rejected sign-in, and real browser cookie sign-in.
    await page.getByLabel('Email address').waitFor({ timeout: 15_000 })
    check((await page.getByLabel('Password').count()) === 1, 'login screen renders Password field', 1)
    check((await page.getByRole('button', { name: 'Sign in' }).count()) === 1, 'login screen renders Sign in button', 1)
    check((await page.getByText(origin).count()) > 0, 'login screen shows page origin', true)

    allowSignIn401 = true
    await page.getByLabel('Email address').fill(sampleEmail)
    const wrongPassword = `${password}-rejected`
    await page.getByLabel('Password').fill(wrongPassword)
    await page.getByRole('button', { name: 'Sign in' }).click()
    const alert = page.getByRole('alert')
    await alert.waitFor({ timeout: 10_000 })
    const alertText = await alert.innerText()
    check(alertText.length > 0 && !alertText.includes(wrongPassword), 'rejected sign-in shows alert without secret', true)
    allowSignIn401 = false

    const preLoginDocCookie = await page.evaluate(() => document.cookie)
    const preLoginXsrf = readCookieValue(preLoginDocCookie, 'XSRF-TOKEN')
    check(Boolean(preLoginXsrf), 'anonymous XSRF-TOKEN cookie readable before sign-in', true)
    check(!preLoginDocCookie.includes('__Host-Drover.Antiforgery'), 'antiforgery cookie hidden from document.cookie', true)

    await page.getByLabel('Password').fill(password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await page.getByText(sampleBot).first().waitFor({ timeout: 15_000 })
    allowSession401 = false

    const cookies = await context.cookies(origin)
    const cookieByName = new Map(cookies.map((cookie) => [cookie.name, cookie]))
    const sessionCookie = cookieByName.get('__Host-Drover.Session')
    const knownCookie = cookieByName.get('__Host-Drover.Known')
    const antiforgeryCookie = cookieByName.get('__Host-Drover.Antiforgery')
    const xsrfCookie = cookieByName.get('XSRF-TOKEN')
    check(Boolean(sessionCookie) && sessionCookie.httpOnly && sessionCookie.secure, '__Host-Drover.Session is HttpOnly+Secure', true)
    check(Boolean(knownCookie) && knownCookie.httpOnly && knownCookie.secure, '__Host-Drover.Known is HttpOnly+Secure', true)
    check(Boolean(antiforgeryCookie) && antiforgeryCookie.httpOnly && antiforgeryCookie.secure, '__Host-Drover.Antiforgery is HttpOnly+Secure', true)
    check(Boolean(xsrfCookie) && !xsrfCookie.httpOnly && xsrfCookie.secure, 'XSRF-TOKEN is readable+Secure', true)

    const postLoginDocCookie = await page.evaluate(() => document.cookie)
    const postLoginXsrf = readCookieValue(postLoginDocCookie, 'XSRF-TOKEN')
    check(Boolean(postLoginXsrf) && postLoginXsrf !== preLoginXsrf, 'sign-in rotated XSRF-TOKEN', true)
    check(!postLoginDocCookie.includes('__Host-Drover.Session'), 'session cookie hidden from document.cookie', true)
    check(!postLoginDocCookie.includes('__Host-Drover.Known'), 'known cookie hidden from document.cookie', true)
    check(!postLoginDocCookie.includes('__Host-Drover.Antiforgery'), 'antiforgery cookie hidden from document.cookie', true)

    const storageDump = await page.evaluate(() =>
        JSON.stringify({
            session: Object.entries(window.sessionStorage),
            local: Object.entries(window.localStorage),
        }),
    )
    check(!storageDump.includes(password), 'browser storage omits password', true)
    check(!storageDump.includes(sessionCookie.value), 'browser storage omits session cookie', true)
    check(
        apiRequests.every((item) => item.path !== '/api/native/session' && !item.hasAuthorization),
        'browser never calls /api/native/session or sends Authorization header',
        true,
    )
    const signInReq = [...apiRequests].reverse().find((item) => item.method === 'POST' && item.path === '/api/sign-in')
    check(Boolean(signInReq?.xsrfHash), 'browser sign-in sent X-XSRF-TOKEN', true)
    evidence.push('verified real Chromium HttpOnly+Secure cookie sign-in, XSRF rotation, and no script cookie/token leakage')

    // 3. Open sample bot chat and stream a real reply from Python API + worker + sample model.
    await openBotChat(page, sampleBot)
    const composer = page.getByLabel(`Message ${sampleBot}`)
    await composer.waitFor({ timeout: 15_000 })
    await composer.fill(sampleHello)
    await page.getByRole('button', { name: 'Send' }).click()
    await page.getByTestId('chat-history').getByText(sampleHello).waitFor({ timeout: 15_000 })
    await page.getByTestId('chat-history').getByText(sampleReply).waitFor({ timeout: 30_000 })
    // Wait for the run to finish so Stop yields back to Chat settings / Send.
    await page.getByRole('button', { name: 'Chat settings' }).waitFor({ timeout: 30_000 })
    check(
        runStreams.some((stream) => stream.status === 200 && stream.contentType.includes('text/event-stream')),
        'real run SSE stream answered 200 text/event-stream',
        true,
    )
    evidence.push(`sent "${sampleHello}" and streamed "${sampleReply}" via SSE from disposable Python worker`)

    // Restore the same conversation directly from its address, without selecting the bot again.
    const conversation = page.url()
    check(/^\/chats\/[a-f0-9-]{36}$/i.test(new URL(conversation).pathname), 'chat has a thread address', true)
    await reloadPage(page, () => {
        reloading = true
    }, () => {
        reloading = false
    })
    await page.getByText(sampleBot).first().waitFor({ timeout: 15_000 })
    check((await page.getByLabel('Email address').count()) === 0, 'reload stayed signed in without Login screen', 0)
    await composer.waitFor({ timeout: 15_000 })
    check(page.url() === conversation, 'reload kept the chat address', true)
    await page.getByTestId('chat-history').getByText(sampleHello).waitFor({ timeout: 15_000 })
    await page.getByTestId('chat-history').getByText(sampleReply).waitFor({ timeout: 15_000 })
    evidence.push('verified page reload restored cookie session and persisted chat history from PostgreSQL')

    // 5. Conversation Markdown export via real Chromium download.
    await page.getByRole('button', { name: 'Chat settings' }).click()
    await page.getByRole('button', { name: 'Export', exact: true }).click()
    const [download] = await Promise.all([
        page.waitForEvent('download', { timeout: 15_000 }),
        page.getByRole('button', { name: 'Save Markdown', exact: true }).click(),
    ])
    const exportFilename = download.suggestedFilename()
    check(exportFilename.endsWith('.md'), 'conversation export filename ends with .md', true)
    const exportTarget = path.join(workDir, exportFilename)
    await download.saveAs(exportTarget)
    const exportedText = await fs.readFile(exportTarget, 'utf8')
    check(exportedText.includes(sampleHello), 'exported Markdown contains sent message', true)
    check(exportedText.includes(sampleReply), 'exported Markdown contains streamed reply', true)
    await page.getByText(/^Saved /).waitFor({ timeout: 10_000 })
    await page.getByRole('button', { name: 'Close', exact: true }).click()
    evidence.push(`exported conversation Markdown in Chromium (${exportFilename}) with sent message and streamed reply`)

    // 6. Project creation, real Chromium filechooser upload over HTTP/1.1, and reload persistence.
    const sampleUploadPath = path.join(workDir, sampleUploadName)
    await fs.writeFile(sampleUploadPath, sampleUploadBody, 'utf8')
    await openMore(page)
    await page.getByRole('button', { name: 'Projects', exact: true }).click()
    await page.getByRole('button', { name: 'New', exact: true }).click()
    await page.getByLabel('Project name').fill(sampleProject)
    await page.getByRole('button', { name: 'Create', exact: true }).click()
    await page.getByText(sampleProject, { exact: true }).first().waitFor({ timeout: 15_000 })
    await page.getByText(sampleProject, { exact: true }).first().click()
    await page.getByRole('button', { name: 'Files', exact: true }).last().click()
    await page.getByRole('button', { name: 'Upload file', exact: true }).waitFor({ timeout: 15_000 })
    await page.getByText('No shared files.').waitFor({ timeout: 15_000 })

    const [chooser] = await Promise.all([
        page.waitForEvent('filechooser', { timeout: 15_000 }),
        page.getByRole('button', { name: 'Upload file', exact: true }).click(),
    ])
    await chooser.setFiles(sampleUploadPath)
    await page.getByText(sampleUploadName, { exact: true }).first().waitFor({ timeout: 15_000 })
    check(
        (await page.getByText('No shared files.').count()) === 0,
        'uploaded project file replaced empty files state',
        0,
    )
    check(
        projectUploads.length === 1 &&
            projectUploads[0].status === 201 &&
            projectUploads[0].name === sampleUploadName &&
            projectUploads[0].contentType === 'application/octet-stream' &&
            projectUploads[0].location.includes('/projects/') &&
            projectUploads[0].hasXsrf &&
            !projectUploads[0].hasAuthorization,
        'real Chromium filechooser project file upload succeeded over HTTP/1.1 without retry',
        true,
    )
    const downloadStatus = await page.evaluate(async (locationPath) => {
        const res = await fetch(locationPath, { credentials: 'include', redirect: 'manual' })
        return { status: res.status, text: await res.text() }
    }, projectUploads[0].location)
    check(
        downloadStatus.status === 200 && downloadStatus.text === sampleUploadBody,
        'uploaded project file bytes match sample payload on loopback server',
        true,
    )

    await reloadPage(page, () => {
        reloading = true
    }, () => {
        reloading = false
    })
    await openMore(page)
    await page.getByRole('button', { name: 'Projects', exact: true }).click()
    await page.getByText(sampleProject, { exact: true }).first().waitFor({ timeout: 15_000 })
    await page.getByText(sampleProject, { exact: true }).first().click()
    await page.getByRole('button', { name: 'Files', exact: true }).last().click()
    await page.getByText(sampleUploadName, { exact: true }).first().waitFor({ timeout: 15_000 })
    evidence.push(
        `created ${sampleProject}, uploaded ${sampleUploadName} via Chromium filechooser over HTTP/1.1, verified stored bytes, and confirmed persistence across reload`,
    )

    // 7. Sign-out and reload stays signed out.
    allowSession401 = true
    await page.getByRole('button', { name: 'Settings', exact: true }).click()
    await page.getByRole('button', { name: 'Sign out', exact: true }).click()
    await page.getByLabel('Email address').waitFor({ timeout: 15_000 })
    const afterSignOutCookies = await context.cookies(origin)
    check(
        !afterSignOutCookies.some((cookie) => cookie.name === '__Host-Drover.Session'),
        'sign-out cleared __Host-Drover.Session cookie',
        true,
    )
    await reloadPage(page, () => {
        reloading = true
    }, () => {
        reloading = false
    })
    await page.getByLabel('Email address').waitFor({ timeout: 15_000 })
    check((await page.getByRole('button', { name: 'Sign in' }).count()) === 1, 'reload after sign-out stays signed out', 1)
    evidence.push('verified sign-out cleared __Host-Drover.Session and reload stayed signed out')

    check(closedRegistration.size > 0, 'server reports public registration closed', true)
    check(closedSetup.size > 0, 'existing server reports first-account setup closed', true)
    if (failures.length > 0) {
        matrix.push({ step: 'zero unexpected browser errors, CSP violations, or HTTP failures', ok: false })
        throw new Error(`Unexpected browser errors:\n${failures.join('\n')}`)
    }
    check(true, 'zero unexpected browser errors, CSP violations, or HTTP failures', 0, 0)
    await context.close()
}

async function reloadPage(page, start, finish) {
    start()
    try {
        await page.reload({ waitUntil: 'domcontentloaded' })
    } finally {
        finish()
    }
}

async function openBotChat(page, botName) {
    const composer = page.getByLabel(`Message ${botName}`)
    if ((await composer.count()) > 0 && (await composer.isVisible())) return
    await page.getByText(botName, { exact: true }).first().click()
    await composer.waitFor({ timeout: 15_000 })
}

async function resolvePythonRuntime() {
    const requested = process.env.DROVER_SMOKE_PYTHON_RUNTIME?.trim().toLowerCase()
    const hostPython = python(repository)
    if (requested === 'docker') return { mode: 'docker' }
    try {
        await fs.access(hostPython)
        return { mode: 'host', python: hostPython }
    } catch {
        if (requested === 'host') {
            throw new Error('No host Python environment. Run uv sync --locked in backend/, or set DROVER_SMOKE_PYTHON.')
        }
        return { mode: 'docker' }
    }
}

async function ensureServerImage(runId) {
    if (process.env.DROVER_SMOKE_SERVER_IMAGE) return process.env.DROVER_SMOKE_SERVER_IMAGE
    const tag = `drover-browser-smoke-server:${runId}`
    owned.builtImage = tag
    await run('docker', ['build', '--target', 'server', '-t', tag, repository])
    return tag
}

async function initDockerVolumes(image, keysVolume, filesVolume) {
    const script = [
        'import base64, os, secrets',
        'for d in ("/run/keys", "/var/lib/drover/files"):',
        '    os.makedirs(d, mode=0o700, exist_ok=True)',
        '    os.chown(d, 1654, 1654)',
        '    os.chmod(d, 0o700)',
        'for name in ("tickets", "vault"):',
        '    p = os.path.join("/run/keys", name)',
        '    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii") + "\\n"',
        '    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o400)',
        '    try:',
        '        os.write(fd, key.encode("ascii"))',
        '    finally:',
        '        os.close(fd)',
        '    os.chown(p, 1654, 1654)',
        '    os.chmod(p, 0o400)',
    ].join('\n')
    await run('docker', [
        'run',
        '--rm',
        '--user',
        '0:0',
        '--entrypoint',
        'python',
        '-v',
        `${keysVolume}:/run/keys`,
        '-v',
        `${filesVolume}:/var/lib/drover/files`,
        image,
        '-c',
        script,
    ])
}

async function startPostgres(runId, { pgPort, serverPort, password }) {
    const name = `drover-browser-pg-${runId}`
    owned.containers.push(name)
    const args = [
        'run',
        '-d',
        '--name',
        name,
        '--tmpfs',
        '/var/lib/postgresql/data:rw,size=512m',
        '-e',
        'POSTGRES_PASSWORD',
    ]
    if (pgPort) args.push('-p', `127.0.0.1:${pgPort}:5432`)
    if (serverPort) args.push('-p', `127.0.0.1:${serverPort}:${serverPort}`)
    if (serverPort && process.platform === 'linux') {
        args.push('--add-host', 'host.docker.internal:host-gateway')
    }
    args.push(postgresImage)
    const start = run('docker', args, { env: { ...process.env, POSTGRES_PASSWORD: password } })
    owned.starting.push(start)
    await start
    const deadline = Date.now() + 60_000
    while (Date.now() < deadline) {
        const ready = await run('docker', ['exec', name, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres'], {
            allowFail: true,
        })
        if (ready.code === 0) return name
        await sleep(500)
    }
    throw new Error('The disposable PostgreSQL container did not become ready.')
}

function startHostProcess(pythonBin, args, env, logFile) {
    if (cleaning) throw new Error('The browser smoke is stopping.')
    const child = spawn(pythonBin, ['-m', 'drover', ...args], {
        cwd: path.join(repository, 'backend'),
        env,
        stdio: ['ignore', 'pipe', 'pipe'],
    })
    attachChild(child, logFile)
    return child
}

function startDockerProcess(name, args, logFile) {
    if (cleaning) throw new Error('The browser smoke is stopping.')
    owned.containers.push(name)
    const child = spawn('docker', ['run', '--name', name, ...args], {
        cwd: repository,
        stdio: ['ignore', 'pipe', 'pipe'],
    })
    attachChild(child, logFile)
    return child
}

function attachChild(child, logFile) {
    owned.processes.push(child)
    child.on('error', () => {
        child.failedToStart = true
    })
    const write = (chunk) => {
        fs.appendFile(logFile, chunk).catch(() => {})
    }
    child.stdout.on('data', write)
    child.stderr.on('data', write)
}

async function writeEnvFile(filePath, env) {
    // Drop host OS paths/locale variables so the Linux container keeps its own PATH and /tmp.
    const drop = new Set(['PATH', 'TMPDIR', 'LANG'])
    const lines = Object.entries(env)
        .filter(([key]) => !drop.has(key))
        .map(([key, value]) => `${key}=${value}`)
    await fs.writeFile(filePath, `${lines.join('\n')}\n`, { mode: 0o600 })
    return filePath
}

async function waitForReady(origin, child) {
    const deadline = Date.now() + 180_000
    while (Date.now() < deadline) {
        if (stopped(child)) {
            throw new Error('The disposable Python API exited before it was ready.')
        }
        try {
            const response = await fetch(`${origin}/health/ready`)
            if (response.ok) return
        } catch {
            // The server is still starting.
        }
        await sleep(500)
    }
    throw new Error('The disposable Python API did not become ready.')
}

async function waitForSetupCode(logFile) {
    const deadline = Date.now() + 30_000
    while (Date.now() < deadline) {
        const text = await fs.readFile(logFile, 'utf8').catch(() => '')
        const match = text.match(/setup code ([A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4})/)
        if (match) return match[1]
        await sleep(250)
    }
    throw new Error('The disposable Python API log did not print a setup code.')
}

function cleanup() {
    cleaning ??= removeOwned()
    return cleaning
}

async function removeOwned() {
    if (owned.browser) await owned.browser.close().catch(() => {})
    await Promise.all(
        owned.processes.map(async (child) => {
            if (stopped(child)) return
            child.kill('SIGTERM')
            await waitExit(child, 10_000)
            if (stopped(child)) return
            child.kill('SIGKILL')
            await waitExit(child, 5_000)
        }),
    )
    if (owned.model) await owned.model.close().catch(() => {})
    await Promise.all(owned.starting.map((pending) => pending.catch(() => {})))
    for (const container of [...owned.containers].reverse()) {
        await run('docker', ['rm', '-f', '-v', container], { allowFail: true })
    }
    for (const volume of owned.volumes) {
        await run('docker', ['volume', 'rm', '-f', volume], { allowFail: true })
    }
    if (owned.builtImage) {
        await run('docker', ['image', 'rm', owned.builtImage], { allowFail: true })
    }
    if (owned.work) await fs.rm(owned.work, { recursive: true, force: true }).catch(() => {})
}

function readCookieValue(cookieHeader, name) {
    for (const part of String(cookieHeader ?? '').split(';')) {
        const trimmed = part.trim()
        const eq = trimmed.indexOf('=')
        if (eq > 0 && trimmed.slice(0, eq) === name) return trimmed.slice(eq + 1)
    }
    return null
}

function sha256(value) {
    return createHash('sha256').update(value).digest('hex')
}

function printMatrix() {
    console.log('Browser smoke matrix:')
    for (const row of matrix) console.log(`- ${row.ok ? 'pass' : 'fail'}: ${row.step}`)
}

function check(ok, step, expected, observed) {
    matrix.push({ step, ok: Boolean(ok) })
    if (ok) return
    // Never print response bodies, cookie values, passwords, or setup codes.
    const actual = typeof observed === 'number' || typeof observed === 'boolean' ? `, observed ${observed}` : ''
    throw new Error(`${step}: expected ${JSON.stringify(expected)}${actual}`)
}

function secret() {
    return randomBytes(18).toString('base64url')
}

function freePort() {
    return new Promise((resolve, reject) => {
        const server = net.createServer()
        server.listen(0, '127.0.0.1', () => {
            const address = server.address()
            server.close((error) => (error ? reject(error) : resolve(address.port)))
        })
        server.on('error', reject)
    })
}

function run(command, args, { allowFail = false, env = process.env } = {}) {
    return new Promise((resolve, reject) => {
        const child = spawn(command, args, { env, stdio: ['ignore', 'pipe', 'pipe'] })
        let stdout = ''
        let stderr = ''
        child.stdout.on('data', (chunk) => {
            stdout += chunk
        })
        child.stderr.on('data', (chunk) => {
            stderr += chunk
        })
        child.on('error', reject)
        child.on('close', (code) => {
            if (code !== 0 && !allowFail) {
                reject(new Error(`${command} ${args[0]} failed (${code})`))
                return
            }
            resolve({ code, stdout, stderr })
        })
    })
}

function stopped(child) {
    return child.exitCode !== null || child.signalCode !== null || child.failedToStart === true
}

function waitExit(child, ms) {
    if (stopped(child)) return Promise.resolve()
    return new Promise((resolve) => {
        const timer = setTimeout(resolve, ms)
        const finish = () => {
            clearTimeout(timer)
            resolve()
        }
        child.once('exit', finish)
        child.once('error', finish)
    })
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms))
}
