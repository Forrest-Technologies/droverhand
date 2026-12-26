// Disposable shared-client smoke for #1854. Starts its own PostgreSQL, sample model, and the
// Python server and worker, then exercises createApiTransport. Cleans up only those resources.
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { isDeepStrictEqual } from 'node:util'
import { createApiTransport } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { createBrowserEntryTransport } from '../src/browserLiveEntry.ts'
import { StaleModelCatalogSettings } from '../src/catalogSettings.ts'
import { ExtensionProblem } from '../src/extensions.ts'
import { ApiError } from '../src/http.ts'
import { ProjectProblem } from '../src/projects.ts'
import { memoryStore } from '../src/session.ts'
import { SystemStatusProblem } from '../src/systemStatus.ts'
import { exerciseBotInitiative } from './bot-initiative.mjs'
import { exerciseBotNotify } from './bot-notify.mjs'
import { createBrowserSession } from './browser-session.mjs'
import { exerciseConnectors } from './connectors.mjs'
import { sampleAltModelId, sampleFailPrompt, sampleModelId, sampleReply, startSampleModel } from './model.mjs'
import { sampleFiles } from './sample-files.mjs'
import { exerciseSecondSpace } from './second-space.mjs'
import { exerciseSpeech, startSampleSpeech } from './speech.mjs'
import { sampleTheme, sampleThemeExtension } from './sample-theme.mjs'
import { databaseSettings, python, servingSettings, writeKeys } from './python-server.mjs'

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const sampleEmail = 'sample.1854@example.test'
const sampleName = 'Sample 1854'
const sampleBot = 'Sample bot 1854'
const sampleHello = 'Sample 1854 hello'
const sampleRewrite = 'Sample 1854 rewritten reply'
const sampleEdited = 'Sample 1854 edited hello'
const sampleProject = 'Sample project 1854'
const sampleProjectEdited = 'Sample project 1854 edited'
const sampleProjectOther = 'Sample project 1854 other'
const sampleProjectFile = 'sample-1854-bytes.bin'
const sampleProjectBytes = new Uint8Array([
    0x00, 0x53, 0x61, 0x6d, 0x70, 0x6c, 0x65, 0x20, 0x31, 0x38, 0x35, 0x34, 0x0d, 0x0a, 0x80, 0xfe, 0xff,
])
const sampleProjectCleanupFile = 'sample-1854-cleanup.txt'
const sampleProjectCleanupBytes = new TextEncoder().encode('Sample 1854 project file cleaned up with project\n')
const sampleSide = 'Sample 1854 project chat'
const sampleProjectPrompt = 'Sample 1854 retained project chat'
const sampleRetryChat = 'Sample 1854 retry chat'
const sampleRule = 'Sample 1854 hold sample phrase'
const sampleRuleEdited = 'Sample 1854 hold edited phrase'
const samplePhrase = 'Sample 1854 phrase'
const sampleRoutine = 'Sample 1854 review overnight notes'
const sampleRoutineEdited = 'Sample 1854 review overnight notes in Berlin'
const sampleCron = '0 8 * * 1-5'
const sampleCronEdited = '30 9 * * 1-5'
const sampleExtensionId = 'sample.1854.inert'
const sampleExtensionName = 'Sample 1854 extension'
const sampleExtensionDescription = 'Inert sample extension for the #1854 roundtrip.'
const sampleExtensionRuleName = 'Sample 1854 extension rule'
const sampleExtensionPhrase = 'Sample 1854 extension phrase'
const sampleExtensionFile = 'sample-1854.extension.json'
const sampleExtensionPackage = JSON.stringify({
    version: 2,
    id: sampleExtensionId,
    name: sampleExtensionName,
    description: sampleExtensionDescription,
    contents: [
        {
            kind: 'rule',
            name: sampleExtensionRuleName,
            checkpoint: 'before_reply',
            effect: 'block',
            conditions: [{ kind: 'text_contains', entries: [sampleExtensionPhrase] }],
        },
    ],
})
// The image compose.yaml runs, pinned to the same digest.
const postgresImage =
    'pgvector/pgvector:0.8.2-pg17-bookworm@sha256:feb68f4f15446397d8cac7f4fe48fe4586de83160d1fc48b46283312d1a33966'

const owned = {
    work: null,
    container: null,
    starting: null,
    processes: [],
    model: null,
    speech: null,
}

const evidence = []
const matrix = []
let subscription = 0
let cleaning = null

for (const signal of ['SIGINT', 'SIGTERM']) {
    process.once(signal, () => {
        void cleanup().finally(() => process.exit(1))
    })
}

try {
    await main()
    console.log('Shared client smoke passed.')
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
    await fs.access(python(repository)).catch(() => {
        throw new Error('No Python environment. Run uv sync --locked in backend/, or set DROVER_SMOKE_PYTHON.')
    })
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1854-'))
    const keys = path.join(owned.work, 'keys')
    const files = path.join(owned.work, 'files')
    await fs.mkdir(files)
    await writeKeys(keys)

    const pgPort = await freePort()
    const serverPort = await freePort()
    const samplePassword = `Sample-1854-${secret()}`
    const passwords = { superuser: secret(), owner: secret(), app: secret() }

    await startPostgres(pgPort, passwords.superuser)
    owned.model = await startSampleModel()
    const origin = `http://127.0.0.1:${serverPort}`
    const serverLog = path.join(owned.work, 'server.log')
    const initialized = startProcess(
        ['--initialize-database'],
        databaseSettings({ port: pgPort, passwords }),
        path.join(owned.work, 'initialize.log'),
    )
    await waitExit(initialized, 120_000)
    check(initialized.exitCode === 0, 'database initialized', 0, initialized.exitCode)
    // The server and the worker sign in as drover_app and never hold the other two passwords.
    const serving = servingSettings({ pgPort, appPassword: passwords.app, serverPort, keys, files })
    const server = startProcess([], serving, serverLog)
    await waitForReady(origin, server)
    const worker = startProcess(['--worker'], serving, path.join(owned.work, 'worker.log'))
    const setupCode = await waitForSetupCode(serverLog)

    const store = memoryStore()
    const hostFiles = sampleFiles()
    const request = createApiTransport({ mode: 'device', store, files: hostFiles })
    const browser = createBrowserSession(origin)
    const browserRequest = createBrowserEntryTransport({
        pageOrigin: origin,
        fetch: browser.fetch,
        readCookie: browser.readCookie,
    })

    const { person, scope, restored, preLoginXsrf } = await exerciseFirstAccount({
        origin,
        setupCode,
        password: samplePassword,
        store,
        request,
        browser,
        browserRequest,
    })

    const connection = await exerciseModelConnections(request, scope, owned.model)

    await exerciseModelCatalogSettings(request, scope, owned.model, connection)

    await exerciseStatusReads(request, scope, origin)

    await exerciseExtensions(request, scope, { restored, files: hostFiles })

    await exerciseSpaceThemes(request, scope)

    const { ownerId, rotatedXsrfHash } = await exerciseBrowserSession({
        origin,
        password: samplePassword,
        scope,
        connection,
        model: owned.model,
        browser,
        browserRequest,
        preLoginXsrf,
    })

    await exerciseEditor(request, scope, connection)
    await refuse(
        request('removeModelConnection', { ...scope, connection }),
        'in-use model connection removal refused',
        { status: 409 },
    )
    const afterInUse = await request('connections', scope)
    check(afterInUse.some((item) => item.id === connection), 'in-use model connection kept', true)
    evidence.push('refused removing the model connection while the sample bot uses it')

    const bots = await request('bots', scope)
    const bot = bots.find((item) => item.name === sampleBot)
    check(Boolean(bot), 'sample bot listed', sampleBot, bots.map((item) => item.name).join(', ') || '(none)')
    evidence.push(`listed sample bot ${bot.id}`)

    await exerciseAutomation(request, scope, bot)

    const beforeOpen = await request('inbox', scope)
    const opened = await request('open', { ...scope, bot: bot.id })
    check(opened.isMain === true, 'opened thread is main', true, opened.isMain)
    check(opened.botId === bot.id, 'opened thread bot', bot.id, opened.botId)
    const inbox = await request('inbox', scope)
    check(
        inbox.some((thread) => thread.id === opened.id),
        'inbox contains main thread',
        opened.id,
        inbox.map((thread) => thread.id).join(', ') || '(empty)',
    )
    evidence.push(`opened main thread ${opened.id}; inbox had ${beforeOpen.length} then ${inbox.length}`)

    const emptyHistory = await request('history', { ...scope, thread: opened.id })
    check(emptyHistory.summary.id === opened.id, 'history thread', opened.id, emptyHistory.summary.id)
    evidence.push(`history before send had ${emptyHistory.messages.length} messages`)

    const sent = await request('send', { ...scope, thread: opened.id, text: sampleHello })
    check(sent.message.text === sampleHello, 'sent text', sampleHello, sent.message.text)
    check(typeof sent.run === 'string' && sent.run.length > 0, 'send returned a run', 'run id', sent.run)
    evidence.push(`sent ${sampleHello} as run ${sent.run}`)

    const watched = await watchRun(request, scope, sent.run, 'completed', 'run stream')
    const liveText = watched.live.map((item) => item.text).find((text) => text.includes(sampleReply)) ?? watched.live.at(-1)?.text
    check(liveText === sampleReply, 'streamed reply', sampleReply, liveText)
    evidence.push(`run stream completed with ${sampleReply}`)

    const replay = await watchRun(request, scope, sent.run, 'completed', 'run replay')
    const replayText = replay.live.map((item) => item.text).find((text) => text.includes(sampleReply)) ?? replay.live.at(-1)?.text
    check(replayText === sampleReply, 'replayed reply', sampleReply, replayText)
    evidence.push('replayed the completed run from sequence 0')

    const history = await request('history', { ...scope, thread: opened.id })
    const texts = history.messages.map((message) => message.text)
    check(texts.includes(sampleHello), 'history has sample hello', sampleHello, texts.join(' | '))
    check(texts.includes(sampleReply), 'history has sample reply', sampleReply, texts.join(' | '))
    evidence.push(`history after send: ${texts.join(' | ')}`)

    await exerciseMappedActions(request, scope, {
        bot,
        thread: opened,
        connection,
        history,
        files: hostFiles,
    })

    await request('seen', { ...scope, thread: opened.id })
    const seenInbox = await request('inbox', scope)
    const seenThread = seenInbox.find((thread) => thread.id === opened.id)
    check(seenThread?.attention?.hasNew !== true, 'seen cleared hasNew', false, seenThread?.attention?.hasNew)
    evidence.push('marked the main thread seen')

    owned.speech = await startSampleSpeech()
    await exerciseSpeech({
        request,
        // The sign-in from the browser session above, so speech spends no further sign-in attempt.
        browser: {
            request: browserRequest,
            session: browser,
            origin,
            send: fetch,
            staleXsrf: preLoginXsrf,
            signOut: () => endBrowserSession({ origin, scope, browser, browserRequest, rotatedXsrfHash }),
        },
        scope,
        bot: bot.id,
        thread: opened.id,
        speech: owned.speech,
        settle: (run) => watchRun(request, scope, run, 'completed', 'run to read aloud'),
        check,
        refuse,
    })
    evidence.push('read sample text and two messages aloud and transcribed two sample recordings through a temporary model')
    evidence.push('read aloud and transcribed in browser mode with cookies and XSRF, without retries, and refused both after sign-out')

    const receipt = await request('exportBot', { ...scope, bot: bot.id })
    const exported = hostFiles.saved.find((file) => file.name === receipt.fileName)
    check(Boolean(exported), 'bot file saved', true)
    const file = new TextDecoder().decode(exported.bytes)
    const preview = await request('previewBotImport', { ...scope, file })
    check(preview.canImport && preview.name === bot.name, 'bot file preview matches', true)
    const copy = await request('importBot', { ...scope, reviewId: preview.reviewId, confirmed: true })
    check(copy.id !== bot.id && copy.status === 'paused', 'import created a distinct paused bot', true)
    const copied = await request('definition', { ...scope, bot: copy.id })
    check(copied.instructions === JSON.parse(file).instructions, 'import preserved instructions', true)

    const restoredAfter = await restored('resume', { address: origin })
    check(restoredAfter?.account === sampleEmail, 'restore still signed in before logout', sampleEmail, restoredAfter?.account)

    await request('logout', scope)
    const afterLogout = await restored('resume', { address: origin })
    check(afterLogout == null, 'restore after sign-out', null, afterLogout)
    await refuse(request('inbox', scope), 'inbox after sign-out refused')
    evidence.push('sign-out cleared the device session')

    const signedBackIn = await request('login', { address: origin, email: sampleEmail, password: samplePassword })
    check(signedBackIn.account === sampleEmail, 'device login account', sampleEmail, signedBackIn.account)
    check(signedBackIn.displayName === sampleName, 'device login display name', sampleName, signedBackIn.displayName)
    check(signedBackIn.sessionOnly === false, 'device login stored a session', false, signedBackIn.sessionOnly)
    check(Array.isArray(signedBackIn.spaces) && signedBackIn.spaces.length === 1, 'device login space count', 1, signedBackIn.spaces?.length)
    await request('logout', scope)
    const freshAfterSignOut = createApiTransport({ mode: 'device', store })
    const afterSecondLogout = await freshAfterSignOut('resume', { address: origin })
    check(afterSecondLogout == null, 'restore after device login sign-out', null, afterSecondLogout)
    evidence.push(`signed in again via device login as ${person.displayName} <${person.account}> and signed out`)
    check(server.exitCode === null && worker.exitCode === null, 'server and worker stayed up', true)

    let open
    await exerciseSecondSpace({
        origin,
        first: { email: sampleEmail, password: samplePassword },
        spare: JSON.parse(sampleExtensionPackage),
        check,
        refuse,
        // Open registration forbids private addresses, which the loopback sample model needs, so
        // the API restarts only now that every run is over. The worker keeps running.
        reopen: async () => {
            await stopProcess(server)
            const settings = { pgPort, appPassword: passwords.app, serverPort, keys, files, openRegistration: true }
            open = startProcess([], servingSettings(settings), serverLog)
            await waitForReady(origin, open)
        },
    })
    check(open.exitCode === null && worker.exitCode === null, 'reopened server and worker stayed up', true)
    evidence.push('kept a second registered space apart: extension and theme lists, stale requests and non-member routes')

    // Pairing and refresh share the sign-in attempt limit (ten a minute for each address), so this
    // phase gets a restarted API and uses eight of them. It goes back to the default settings.
    await stopProcess(open)
    const last = startProcess([], serving, serverLog)
    await waitForReady(origin, last)
    await request('login', { address: origin, email: sampleEmail, password: samplePassword })
    await exerciseConnectors({
        origin,
        request,
        scope,
        botName: sampleBot,
        expire: (connector) =>
            run(python(repository), [path.join(repository, 'client/integration/expire_pairing.py'), scope.space, ownerId, connector], {
                env: {
                    PYTHONPATH: path.join(repository, 'backend'),
                    PYTHONDONTWRITEBYTECODE: '1',
                    Database__Port: String(pgPort),
                    Database__AppPassword: passwords.app,
                },
            }),
        logs: async () => {
            const files = [serverLog, path.join(owned.work, 'worker.log')]
            return (await Promise.all(files.map((file) => fs.readFile(file, 'utf8')))).join('')
        },
        check,
        refuse,
    })
    await request('logout')
    check(last.exitCode === null && worker.exitCode === null, 'connector phase server and worker stayed up', true)
    evidence.push('listed, limited and removed a simulated computer; refused superseded, expired and used codes')

    // Two more sign-ins need four attempts, more than the connector phase left in this window.
    await stopProcess(last)
    const notifying = startProcess([], serving, serverLog)
    await waitForReady(origin, notifying)
    await exerciseBotNotify({
        origin,
        account: { email: sampleEmail, password: samplePassword },
        bot: bot.id,
        sibling: copy.id,
        check,
        refuse,
    })
    check(notifying.exitCode === null && worker.exitCode === null, 'notification phase server and worker stayed up', true)
    evidence.push('muted and unmuted one bot across two sessions; the sibling kept its own choice and a missing bot answered 404')

    // The imported copy is paused and has never chatted. One more sign-in fits this window.
    await exerciseBotInitiative({
        origin,
        account: { email: sampleEmail, password: samplePassword },
        bot: copy.id,
        sibling: bot.id,
        check,
        refuse,
    })
    check(notifying.exitCode === null && worker.exitCode === null, 'initiative phase server and worker stayed up', true)
    evidence.push("saved, paused, resumed and partly edited one person's initiative at level off; read, edited and removed their plan; refused an unknown and a paused lead")
}

async function exerciseFirstAccount({ origin, setupCode, password, store, request, browser, browserRequest }) {
    const account = (server, code = setupCode) => ({
        server,
        email: sampleEmail,
        displayName: sampleName,
        password,
        setupCode: code,
    })

    await refuse(browserRequest('setupStatus', { server: 'https://other.example' }), 'browser foreign setupStatus refused')
    await refuse(
        browserRequest('createFirstAccount', account('https://other.example')),
        'browser foreign createFirstAccount refused',
    )
    check(browser.calls.length === 0, 'browser foreign origin sent nothing', 0, browser.calls.length)

    const browserOpen = await browserRequest('setupStatus', { server: origin })
    check(browserOpen.open === true, 'browser setup status open', true, browserOpen.open)
    check(browserOpen.requiresCode === true, 'browser setup status requires code', true, browserOpen.requiresCode)

    const deviceOpen = await request('setupStatus', { server: origin })
    check(deviceOpen.open === true, 'device setup status open', true, deviceOpen.open)
    check(deviceOpen.requiresCode === true, 'device setup status requires code', true, deviceOpen.requiresCode)
    check((await request('address')) === null, 'setupStatus remembers no server', null, await request('address'))

    await refuse(
        request('createFirstAccount', account(origin, null)),
        'createFirstAccount without setup code refused',
        { status: 403, secrets: [password, setupCode] },
    )
    const stillOpen = await request('setupStatus', { server: origin })
    check(stillOpen.open === true, 'setup stays open after refusal', true, stillOpen.open)
    const afterRefusal = createApiTransport({ mode: 'device', store })
    check((await afterRefusal('address')) === null, 'refused setup stores no server', null, await afterRefusal('address'))
    evidence.push('verified open setup status and refused setup without the code')

    const person = await request('createFirstAccount', account(origin))
    check(person.account === sampleEmail, 'first account email', sampleEmail, person.account)
    check(person.displayName === sampleName, 'first account display name', sampleName, person.displayName)
    check(person.sessionOnly === false, 'first account stored a device session', false, person.sessionOnly)
    check(Array.isArray(person.spaces) && person.spaces.length === 1, 'first account space count', 1, person.spaces?.length)
    check(person.spaces[0]?.role === 'owner', 'first account space role', 'owner', person.spaces[0]?.role)
    const serializedPerson = JSON.stringify(person)
    check(!serializedPerson.includes(password), 'first account answer hides password', true)
    check(!serializedPerson.includes(setupCode), 'first account answer hides setup code', true)
    const space = person.spaces[0].id
    const scope = { account: person.account, space }
    evidence.push(`created first account ${person.displayName} <${person.account}> via createFirstAccount`)

    const deviceClosed = await request('setupStatus', { server: origin })
    check(deviceClosed.open === false, 'device setup status closed', false, deviceClosed.open)
    check(deviceClosed.requiresCode === false, 'device closed setup requires no code', false, deviceClosed.requiresCode)

    const browserClosed = await browserRequest('setupStatus', { server: origin })
    check(browserClosed.open === false, 'browser setup status closed', false, browserClosed.open)
    check(browserClosed.requiresCode === false, 'browser closed setup requires no code', false, browserClosed.requiresCode)

    await refuse(
        browserRequest('createFirstAccount', account(origin)),
        'closed createFirstAccount refused in browser mode',
        { status: 404, secrets: [password, setupCode] },
    )
    const preLoginXsrf = browser.xsrf()
    check(Boolean(preLoginXsrf), 'browser received anonymous XSRF cookie', true)
    check(browser.isHttpOnly('__Host-Drover.Antiforgery'), 'antiforgery cookie is HttpOnly', true)
    check(!browser.isHttpOnly('XSRF-TOKEN'), 'XSRF-TOKEN cookie is readable by page', true)
    evidence.push('verified closed setup status and 404 refusal on repeat setup')

    const restored = createApiTransport({ mode: 'device', store })
    const address = await restored('address')
    check(address === origin, 'restored origin', origin, address)
    const again = await restored('resume', { address })
    check(again?.account === sampleEmail, 'session restore account', sampleEmail, again?.account)
    evidence.push('session restore returned the first account from the stored refresh token')

    return { person, scope, restored, preLoginXsrf }
}

async function exerciseModelConnections(request, scope, model) {
    const kinds = await request('modelProviderKinds', scope)
    check(Array.isArray(kinds) && kinds.length > 0, 'model provider kinds listed', 'non-empty array', kinds.length)
    const compatible = kinds.find((item) => item.kind === 'openai_compatible')
    check(Boolean(compatible), 'openai_compatible kind offered', true)
    check(compatible?.addressRule === 'required', 'openai_compatible address rule', 'required', compatible?.addressRule)
    check(compatible?.keyRule === 'optional', 'openai_compatible key rule', 'optional', compatible?.keyRule)
    check(kinds.every((item) => item.kind !== 'openai_signin' && item.signIn !== true), 'provider kinds omit sign-in kinds', true)

    const initial = await request('connections', scope)
    check(Array.isArray(initial) && initial.length === 0, 'initial model connections empty', 0, initial.length)

    const primary = await request('createModelConnection', {
        ...scope,
        name: 'Sample 1854 model',
        kind: 'openai_compatible',
        baseUrl: model.baseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    check(typeof primary.id === 'string' && primary.id.length > 0, 'created model connection id', 'uuid', primary.id)
    check(primary.name === 'Sample 1854 model', 'created model connection name', 'Sample 1854 model', primary.name)
    check(primary.kind === 'openai_compatible', 'created model connection kind', 'openai_compatible', primary.kind)
    check(primary.status === 'pending', 'created model connection starts pending', 'pending', primary.status)
    check(primary.hasKey === false, 'unkeyed model connection hasKey', false, primary.hasKey)
    check(!('apiKey' in primary), 'created model connection omits apiKey', true)

    const tested = await request('testModelConnection', { ...scope, connection: primary.id })
    check(tested.succeeded === true, 'primary model connection test succeeded', true, tested.succeeded)
    check(tested.failure === null, 'primary model connection test failure', null, tested.failure)
    check(typeof tested.message === 'string' && tested.message.length > 0, 'primary model connection test message', 'non-empty string')
    check(tested.connection.id === primary.id, 'primary test connection id', primary.id, tested.connection.id)
    check(tested.connection.status === 'ready', 'primary model connection status ready', 'ready', tested.connection.status)

    const refreshed = await request('fetchCatalog', { ...scope, connection: primary.id })
    check(refreshed.succeeded === true, 'catalog refresh succeeded', true, refreshed.succeeded)
    check(refreshed.models.some((item) => item.model === sampleModelId), 'refreshed catalog has sample model', true)
    check(refreshed.models.some((item) => item.model === sampleAltModelId), 'refreshed catalog has alternate model', true)

    const catalog = await request('catalog', { ...scope, connection: primary.id })
    check(catalog.some((item) => item.model === sampleModelId), 'saved catalog has sample model', true)
    check(catalog.some((item) => item.model === sampleAltModelId), 'saved catalog has alternate model', true)
    evidence.push(`created, tested, and refreshed primary model connection ${primary.id}`)

    const sampleKey1 = `sample-1854-key-${secret()}`
    const sampleKey2 = `sample-1854-key-${secret()}`
    const keyed = await request('createModelConnection', {
        ...scope,
        name: 'Sample 1854 keyed model',
        kind: 'openai_compatible',
        baseUrl: model.baseUrl,
        apiKey: sampleKey1,
        defaultModel: sampleModelId,
    })
    check(keyed.hasKey === true, 'keyed model connection hasKey', true, keyed.hasKey)
    check(keyed.status === 'pending', 'keyed model connection starts pending', 'pending', keyed.status)
    check(!JSON.stringify(keyed).includes(sampleKey1), 'keyed create answer hides key', true)

    const keyedTest = await request('testModelConnection', { ...scope, connection: keyed.id })
    check(keyedTest.succeeded === true, 'keyed model connection test succeeded', true, keyedTest.succeeded)
    check(keyedTest.connection.status === 'ready', 'keyed model connection ready', 'ready', keyedTest.connection.status)
    check(model.hasBearerHit(sampleKey1), 'sample model received initial bearer key', true)
    check(!JSON.stringify(keyedTest).includes(sampleKey1), 'keyed test answer hides key', true)

    const rekeyed = await request('rekeyModelConnection', {
        ...scope,
        connection: keyed.id,
        apiKey: sampleKey2,
    })
    check(rekeyed.id === keyed.id, 'rekeyed connection id', keyed.id, rekeyed.id)
    check(rekeyed.hasKey === true, 'rekeyed connection hasKey', true, rekeyed.hasKey)
    check(rekeyed.status === 'pending', 'rekeyed connection resets to pending', 'pending', rekeyed.status)
    check(!JSON.stringify(rekeyed).includes(sampleKey1), 'rekey answer hides previous key', true)
    check(!JSON.stringify(rekeyed).includes(sampleKey2), 'rekey answer hides new key', true)

    const rekeyedTest = await request('testModelConnection', { ...scope, connection: keyed.id })
    check(rekeyedTest.succeeded === true, 'rekeyed model connection test succeeded', true, rekeyedTest.succeeded)
    check(rekeyedTest.connection.status === 'ready', 'rekeyed model connection ready', 'ready', rekeyedTest.connection.status)
    check(model.hasBearerHit(sampleKey2), 'sample model received rotated bearer key', true)

    const badKey = `bad ${sampleKey2}`
    await refuse(
        request('rekeyModelConnection', { ...scope, connection: keyed.id, apiKey: badKey }),
        'whitespace model key refused',
        { status: 400, secrets: [badKey, sampleKey2] },
    )

    const removedKeyed = await request('removeModelConnection', { ...scope, connection: keyed.id })
    check(removedKeyed === undefined, 'removed keyed model connection', undefined, removedKeyed)

    const unreachable = await request('createModelConnection', {
        ...scope,
        name: 'Sample 1854 unreachable model',
        kind: 'openai_compatible',
        baseUrl: `${model.origin}/unreachable/v1`,
        apiKey: null,
    })
    const failedTest = await request('testModelConnection', { ...scope, connection: unreachable.id })
    check(failedTest.succeeded === false, 'unreachable model test failed', false, failedTest.succeeded)
    check(failedTest.failure === 'unreachable', 'unreachable model test reason', 'unreachable', failedTest.failure)
    check(failedTest.connection.status === 'failed', 'unreachable model connection status', 'failed', failedTest.connection.status)
    await request('removeModelConnection', { ...scope, connection: unreachable.id })

    await refuse(
        request('removeModelConnection', { ...scope, connection: '00000000-0000-4000-8000-000000000002' }),
        'missing model connection removal refused',
        { status: 404 },
    )

    const listed = await request('connections', scope)
    check(listed.length === 1 && listed[0]?.id === primary.id, 'only primary model connection remains', true)
    evidence.push('verified keyed create, test, rekey, unreachable test failure, and removal')
    return primary.id
}

async function exerciseModelCatalogSettings(request, scope, model, primaryConnection) {
    const disposable = await request('createModelConnection', {
        ...scope,
        name: 'Sample 1854 catalog model',
        kind: 'openai_compatible',
        baseUrl: model.baseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    const tested = await request('testModelConnection', { ...scope, connection: disposable.id })
    check(tested.succeeded === true, 'disposable catalog connection test succeeded', true, tested.succeeded)
    check(tested.connection.status === 'ready', 'disposable catalog connection ready', 'ready', tested.connection.status)

    const refreshed = await request('fetchCatalog', { ...scope, connection: disposable.id })
    check(refreshed.succeeded === true, 'disposable catalog refresh succeeded', true, refreshed.succeeded)
    check(
        refreshed.models.some((item) => item.model === sampleModelId) &&
            refreshed.models.some((item) => item.model === sampleAltModelId),
        'disposable catalog lists sample models',
        true,
    )

    const initialSpaceModels = await request('spaceModels', scope)
    check(Array.isArray(initialSpaceModels.models), 'space models listed', 'array')
    check(Array.isArray(initialSpaceModels.unavailable), 'space unavailable connections listed', 'array')
    const initialChoice = initialSpaceModels.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleModelId,
    )
    const initialAltChoice = initialSpaceModels.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleAltModelId,
    )
    const initialPrimaryChoice = initialSpaceModels.models.find(
        (item) => item.connectionId === primaryConnection && item.model === sampleModelId,
    )
    check(Boolean(initialChoice), 'space models includes disposable sample model', true)
    check(Boolean(initialAltChoice), 'space models includes disposable alternate model', true)
    check(Boolean(initialPrimaryChoice), 'space models includes primary sample model', true)
    check(
        initialChoice?.provider === 'Sample 1854 catalog model',
        'space model provider name matches disposable connection',
        'Sample 1854 catalog model',
        initialChoice?.provider,
    )
    check(initialChoice?.favorite === false, 'disposable sample model starts unfavorited', false, initialChoice?.favorite)
    check(
        sameStrings(initialChoice?.reasoningEfforts, []),
        'disposable sample model starts without reasoning efforts',
        true,
    )

    const favOn = await request('setModelFavorite', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        favorite: true,
    })
    check(favOn === undefined, 'setModelFavorite enable result', undefined, favOn)
    const afterFavOn = await request('spaceModels', scope)
    const favorited = afterFavOn.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleModelId,
    )
    const siblingUnfavorited = afterFavOn.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleAltModelId,
    )
    const primaryUnfavorited = afterFavOn.models.find(
        (item) => item.connectionId === primaryConnection && item.model === sampleModelId,
    )
    check(favorited?.favorite === true, 'disposable sample model marked favorite', true, favorited?.favorite)
    check(
        siblingUnfavorited?.favorite === false,
        'disposable alternate model stays unfavorited',
        false,
        siblingUnfavorited?.favorite,
    )
    check(
        primaryUnfavorited?.favorite === false,
        'primary connection sample model stays unfavorited',
        false,
        primaryUnfavorited?.favorite,
    )

    const favOff = await request('setModelFavorite', {
        ...scope,
        connection: disposable.id,
        model: sampleModelId,
        favorite: false,
    })
    check(favOff === undefined, 'setModelFavorite disable result', undefined, favOff)
    const afterFavOff = await request('spaceModels', scope)
    const unfavorited = afterFavOff.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleModelId,
    )
    check(unfavorited?.favorite === false, 'disposable sample model unfavorited', false, unfavorited?.favorite)
    await refuse(
        request('setModelFavorite', {
            ...scope,
            connectionId: '00000000-0000-4000-8000-000000000003',
            model: sampleModelId,
            favorite: true,
        }),
        'missing connection favorite refused',
        { status: 404 },
    )
    evidence.push('verified spaceModels and connection-scoped setModelFavorite toggles and 404 refusal')

    const seeded = await request('setModelSettings', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        capabilities: {
            contextSize: 65536,
            maxOutputSize: 8192,
            reasoning: true,
            reasoningEfforts: ['low', 'high'],
            structuredOutput: true,
        },
        pricing: {
            inputPerMillion: 1.5,
            outputPerMillion: 6.25,
            currency: 'EUR',
        },
    })
    check(seeded.model === sampleModelId, 'seeded catalog settings model', sampleModelId, seeded.model)
    check(seeded.capabilities.contextSize === 65536, 'seeded contextSize', 65536, seeded.capabilities.contextSize)
    check(seeded.capabilities.maxOutputSize === 8192, 'seeded maxOutputSize', 8192, seeded.capabilities.maxOutputSize)
    check(seeded.capabilities.reasoning === true, 'seeded reasoning', true, seeded.capabilities.reasoning)
    check(
        sameStrings(seeded.capabilities.reasoningEfforts, ['low', 'high']),
        'seeded reasoningEfforts',
        true,
    )
    check(
        seeded.capabilities.structuredOutput === true,
        'seeded structuredOutput',
        true,
        seeded.capabilities.structuredOutput,
    )
    check(seeded.capabilities.vision === false, 'seeded vision remains default false', false, seeded.capabilities.vision)
    check(
        seeded.capabilities.visionSetByOperator === false,
        'seeded visionSetByOperator remains false',
        false,
        seeded.capabilities.visionSetByOperator,
    )
    check(seeded.price.inputPerMillion === 1.5, 'seeded inputPerMillion', 1.5, seeded.price.inputPerMillion)
    check(seeded.price.outputPerMillion === 6.25, 'seeded outputPerMillion', 6.25, seeded.price.outputPerMillion)
    check(
        seeded.price.cachedInputPerMillion === null,
        'seeded cachedInputPerMillion unset',
        null,
        seeded.price.cachedInputPerMillion,
    )
    check(seeded.price.currency === 'EUR', 'seeded price currency', 'EUR', seeded.price.currency)
    check(
        sameStringSet(seeded.operatorSet, [
            'contextSize',
            'maxOutputSize',
            'reasoning',
            'reasoningEfforts',
            'structuredOutput',
            'inputPerMillion',
            'outputPerMillion',
        ]),
        'seeded operatorSet lists only edited overrides',
        true,
    )

    const spaceAfterSeed = await request('spaceModels', scope)
    const seededChoice = spaceAfterSeed.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleModelId,
    )
    const primaryAfterSeed = spaceAfterSeed.models.find(
        (item) => item.connectionId === primaryConnection && item.model === sampleModelId,
    )
    check(
        sameStrings(seededChoice?.reasoningEfforts, ['low', 'high']),
        'spaceModels reflects operator reasoningEfforts on disposable connection',
        true,
    )
    check(
        sameStrings(primaryAfterSeed?.reasoningEfforts, []),
        'primary connection reasoningEfforts stays untouched',
        true,
    )

    const afterPriceEdit = await request('setModelSettings', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        pricing: { cachedInputPerMillion: 0.375 },
        previous: seeded,
    })
    check(
        afterPriceEdit.price.cachedInputPerMillion === 0.375,
        'partial pricing edit updated cachedInputPerMillion',
        0.375,
        afterPriceEdit.price.cachedInputPerMillion,
    )
    check(
        afterPriceEdit.price.inputPerMillion === 1.5 &&
            afterPriceEdit.price.outputPerMillion === 6.25 &&
            afterPriceEdit.price.currency === 'EUR',
        'partial pricing edit preserved untouched pricing and currency',
        true,
    )
    check(
        afterPriceEdit.capabilities.contextSize === 65536 &&
            afterPriceEdit.capabilities.maxOutputSize === 8192 &&
            afterPriceEdit.capabilities.reasoning === true &&
            sameStrings(afterPriceEdit.capabilities.reasoningEfforts, ['low', 'high']) &&
            afterPriceEdit.capabilities.structuredOutput === true,
        'partial pricing edit preserved untouched capabilities',
        true,
    )
    check(
        sameStringSet(afterPriceEdit.operatorSet, [
            'contextSize',
            'maxOutputSize',
            'reasoning',
            'reasoningEfforts',
            'structuredOutput',
            'inputPerMillion',
            'outputPerMillion',
            'cachedInputPerMillion',
        ]),
        'partial pricing edit operatorSet preserved prior overrides',
        true,
    )

    const afterCapEdit = await request('setModelSettings', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        capabilities: { contextSize: 131072, imageGeneration: true },
        previous: afterPriceEdit,
    })
    check(
        afterCapEdit.capabilities.contextSize === 131072 && afterCapEdit.capabilities.imageGeneration === true,
        'partial capability edit updated contextSize and imageGeneration',
        true,
    )
    check(
        afterCapEdit.capabilities.maxOutputSize === 8192 &&
            afterCapEdit.capabilities.reasoning === true &&
            sameStrings(afterCapEdit.capabilities.reasoningEfforts, ['low', 'high']) &&
            afterCapEdit.capabilities.structuredOutput === true,
        'partial capability edit preserved untouched capability overrides',
        true,
    )
    check(
        afterCapEdit.price.inputPerMillion === 1.5 &&
            afterCapEdit.price.outputPerMillion === 6.25 &&
            afterCapEdit.price.cachedInputPerMillion === 0.375 &&
            afterCapEdit.price.currency === 'EUR',
        'partial capability edit preserved untouched pricing overrides',
        true,
    )
    check(
        sameStringSet(afterCapEdit.operatorSet, [
            'contextSize',
            'maxOutputSize',
            'reasoning',
            'reasoningEfforts',
            'structuredOutput',
            'imageGeneration',
            'inputPerMillion',
            'outputPerMillion',
            'cachedInputPerMillion',
        ]),
        'partial capability edit operatorSet preserved all overrides',
        true,
    )

    const refreshedAfterEdits = await request('fetchCatalog', { ...scope, connection: disposable.id })
    const afterRefreshEntry = refreshedAfterEdits.models.find((item) => item.model === sampleModelId)
    check(
        afterRefreshEntry?.capabilities.contextSize === 131072 &&
            afterRefreshEntry?.capabilities.imageGeneration === true &&
            afterRefreshEntry?.capabilities.reasoning === true,
        'catalog refresh preserved operator capability overrides',
        true,
    )
    evidence.push('verified partial pricing and capability setModelSettings edits preserved untouched overrides across refresh')

    const staleCap = await refuse(
        request('setModelSettings', {
            ...scope,
            connectionId: disposable.id,
            model: sampleModelId,
            capabilities: { contextSize: 32768 },
            previous: seeded,
        }),
        'stale capability edit refused',
    )
    check(
        staleCap instanceof StaleModelCatalogSettings,
        'stale capability edit threw StaleModelCatalogSettings',
        true,
        staleCap instanceof StaleModelCatalogSettings,
    )
    check(
        staleCap instanceof StaleModelCatalogSettings && staleCap.fields.includes('contextSize'),
        'stale capability edit named contextSize',
        true,
    )
    check(
        staleCap instanceof StaleModelCatalogSettings && staleCap.current.capabilities.contextSize === 131072,
        'stale capability edit returned current contextSize',
        131072,
        staleCap instanceof StaleModelCatalogSettings ? staleCap.current.capabilities.contextSize : undefined,
    )

    const stalePrice = await refuse(
        request('setModelSettings', {
            ...scope,
            connectionId: disposable.id,
            model: sampleModelId,
            pricing: { cachedInputPerMillion: 0.5 },
            previous: seeded,
        }),
        'stale pricing edit refused',
    )
    check(
        stalePrice instanceof StaleModelCatalogSettings,
        'stale pricing edit threw StaleModelCatalogSettings',
        true,
        stalePrice instanceof StaleModelCatalogSettings,
    )
    check(
        stalePrice instanceof StaleModelCatalogSettings && stalePrice.fields.includes('cachedInputPerMillion'),
        'stale pricing edit named cachedInputPerMillion',
        true,
    )
    check(
        stalePrice instanceof StaleModelCatalogSettings && stalePrice.current.price.cachedInputPerMillion === 0.375,
        'stale pricing edit returned current cachedInputPerMillion',
        0.375,
        stalePrice instanceof StaleModelCatalogSettings ? stalePrice.current.price.cachedInputPerMillion : undefined,
    )

    const afterStaleSettings = (await request('catalog', { ...scope, connection: disposable.id })).find(
        (item) => item.model === sampleModelId,
    )
    check(
        afterStaleSettings?.capabilities.contextSize === 131072,
        'stale settings refusals left server contextSize unchanged',
        131072,
        afterStaleSettings?.capabilities.contextSize,
    )
    evidence.push('refused stale capability and pricing edits with StaleModelCatalogSettings without mutating server state')

    const visionOn = await request('setModelVision', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        readsImages: true,
        previous: afterCapEdit,
    })
    check(visionOn.capabilities.vision === true, 'setModelVision enabled vision', true, visionOn.capabilities.vision)
    check(
        visionOn.capabilities.visionSetByOperator === true,
        'setModelVision marked visionSetByOperator',
        true,
        visionOn.capabilities.visionSetByOperator,
    )
    check(visionOn.operatorSet.includes('vision'), 'setModelVision added vision to operatorSet', true)
    check(
        visionOn.capabilities.contextSize === 131072 &&
            visionOn.price.inputPerMillion === 1.5 &&
            visionOn.price.currency === 'EUR',
        'setModelVision preserved existing capability and pricing overrides',
        true,
    )

    const staleVision = await refuse(
        request('setModelVision', {
            ...scope,
            connectionId: disposable.id,
            model: sampleModelId,
            readsImages: false,
            previous: afterCapEdit,
        }),
        'stale vision toggle refused',
    )
    check(
        staleVision instanceof StaleModelCatalogSettings &&
            staleVision.fields.includes('vision') &&
            staleVision.current.capabilities.vision === true,
        'stale vision toggle threw StaleModelCatalogSettings and kept vision on',
        true,
    )

    const visionOff = await request('setModelVision', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        readsImages: false,
        previous: visionOn,
    })
    check(visionOff.capabilities.vision === false, 'setModelVision cleared vision', false, visionOff.capabilities.vision)
    check(
        visionOff.capabilities.visionSetByOperator === false,
        'setModelVision cleared visionSetByOperator',
        false,
        visionOff.capabilities.visionSetByOperator,
    )
    check(!visionOff.operatorSet.includes('vision'), 'setModelVision removed vision from operatorSet', true)
    check(
        visionOff.capabilities.contextSize === 131072 &&
            visionOff.price.inputPerMillion === 1.5 &&
            visionOff.price.currency === 'EUR',
        'clearing vision preserved other overrides',
        true,
    )

    const visionBeforeClear = await request('setModelVision', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        readsImages: true,
        previous: visionOff,
    })
    check(
        visionBeforeClear.capabilities.vision === true && visionBeforeClear.capabilities.visionSetByOperator === true,
        're-enabled vision before clearModelSettings',
        true,
    )
    await refuse(
        request('setModelVision', {
            ...scope,
            connectionId: disposable.id,
            model: 'sample-1854-missing-model',
            readsImages: true,
        }),
        'missing model vision toggle refused',
        { status: 404 },
    )

    const voiceStt = await request('setModelVoice', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        speechToText: true,
        previous: visionBeforeClear,
    })
    check(
        voiceStt.capabilities.speechToText === true &&
            voiceStt.capabilities.textToSpeech === false &&
            voiceStt.capabilities.realtimeVoice === false &&
            voiceStt.capabilities.voiceSetByOperator === true,
        'partial setModelVoice enabled speechToText only',
        true,
    )

    const voiceBoth = await request('setModelVoice', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        textToSpeech: true,
        previous: voiceStt,
    })
    check(
        voiceBoth.capabilities.speechToText === true &&
            voiceBoth.capabilities.textToSpeech === true &&
            voiceBoth.capabilities.realtimeVoice === false &&
            voiceBoth.capabilities.voiceSetByOperator === true,
        'partial setModelVoice enabled textToSpeech while preserving speechToText',
        true,
    )

    const staleVoice = await refuse(
        request('setModelVoice', {
            ...scope,
            connectionId: disposable.id,
            model: sampleModelId,
            textToSpeech: false,
            previous: voiceStt,
        }),
        'stale voice toggle refused',
    )
    check(
        staleVoice instanceof StaleModelCatalogSettings &&
            staleVoice.fields.includes('textToSpeech') &&
            staleVoice.current.capabilities.textToSpeech === true &&
            staleVoice.current.capabilities.speechToText === true,
        'stale voice toggle threw StaleModelCatalogSettings and kept voice flags',
        true,
    )

    const voiceAll = await request('setModelVoice', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        realtimeVoice: true,
        previous: voiceBoth,
    })
    check(
        voiceAll.capabilities.speechToText === true &&
            voiceAll.capabilities.textToSpeech === true &&
            voiceAll.capabilities.realtimeVoice === true &&
            voiceAll.capabilities.voiceSetByOperator === true,
        'partial setModelVoice enabled realtimeVoice while preserving other voice flags',
        true,
    )
    await refuse(
        request('setModelVoice', {
            ...scope,
            connectionId: disposable.id,
            model: 'sample-1854-missing-model',
            speechToText: true,
            textToSpeech: false,
            realtimeVoice: false,
        }),
        'missing model voice toggle refused',
        { status: 404 },
    )
    evidence.push('verified setModelVision and partial setModelVoice toggles, stale refusals, and 404 refusals')

    const cleared = await request('clearModelSettings', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
    })
    check(cleared === undefined, 'clearModelSettings result', undefined, cleared)
    const catalogAfterClear = await request('catalog', { ...scope, connection: disposable.id })
    const entryAfterClear = catalogAfterClear.find((item) => item.model === sampleModelId)
    check(Boolean(entryAfterClear), 'clearModelSettings kept catalog row', true)
    check(
        sameStrings(entryAfterClear?.operatorSet ?? [], []),
        'clearModelSettings emptied operatorSet',
        true,
    )
    check(
        entryAfterClear?.capabilities.contextSize === undefined &&
            entryAfterClear?.capabilities.maxOutputSize === undefined &&
            entryAfterClear?.capabilities.reasoning === false &&
            sameStrings(entryAfterClear?.capabilities.reasoningEfforts, []) &&
            entryAfterClear?.capabilities.structuredOutput === false &&
            entryAfterClear?.capabilities.imageGeneration === false &&
            entryAfterClear?.capabilities.vision === false,
        'clearModelSettings reset operator capabilities including vision',
        true,
    )
    check(
        entryAfterClear?.capabilities.speechToText === true &&
            entryAfterClear?.capabilities.textToSpeech === true &&
            entryAfterClear?.capabilities.realtimeVoice === true,
        'clearModelSettings left voice capabilities intact until cleared',
        true,
    )
    const spaceAfterClear = await request('spaceModels', scope)
    const clearedChoice = spaceAfterClear.models.find(
        (item) => item.connectionId === disposable.id && item.model === sampleModelId,
    )
    check(
        sameStrings(clearedChoice?.reasoningEfforts, []),
        'spaceModels cleared reasoningEfforts after clearModelSettings',
        true,
    )

    const voiceCleared = await request('setModelVoice', {
        ...scope,
        connectionId: disposable.id,
        model: sampleModelId,
        speechToText: false,
        textToSpeech: false,
        realtimeVoice: false,
        previous: voiceAll,
    })
    check(
        voiceCleared.capabilities.speechToText === false &&
            voiceCleared.capabilities.textToSpeech === false &&
            voiceCleared.capabilities.realtimeVoice === false &&
            voiceCleared.capabilities.voiceSetByOperator === false,
        'clearing all voice flags reset voiceSetByOperator',
        true,
    )
    check(
        voiceCleared.capabilities.vision === false &&
            voiceCleared.capabilities.visionSetByOperator === false &&
            voiceCleared.capabilities.contextSize === null &&
            voiceCleared.capabilities.maxOutputSize === null &&
            voiceCleared.price.inputPerMillion === null &&
            voiceCleared.price.outputPerMillion === null &&
            voiceCleared.price.cachedInputPerMillion === null &&
            voiceCleared.price.currency === 'USD' &&
            sameStrings(voiceCleared.operatorSet, []),
        'cleared catalog entry confirmed reset pricing, currency, vision, and operatorSet',
        true,
    )
    await refuse(
        request('clearModelSettings', {
            ...scope,
            connectionId: disposable.id,
            model: 'sample-1854-missing-model',
        }),
        'missing model clearModelSettings refused',
        { status: 404 },
    )

    await request('removeModelConnection', { ...scope, connection: disposable.id })
    const remainingConnections = await request('connections', scope)
    check(
        remainingConnections.length === 1 && remainingConnections[0]?.id === primaryConnection,
        'disposable catalog connection removed and primary kept',
        true,
    )
    const spaceAfterRemove = await request('spaceModels', scope)
    check(
        spaceAfterRemove.models.every((item) => item.connectionId !== disposable.id) &&
            spaceAfterRemove.models.some(
                (item) => item.connectionId === primaryConnection && item.model === sampleModelId,
            ),
        'spaceModels dropped disposable connection and kept primary models',
        true,
    )
    evidence.push('verified clearModelSettings, voice clearing, and disposable catalog connection cleanup')
}

async function exerciseStatusReads(request, scope, origin) {
    const accountPolicy = await request('policyStatus', { account: scope.account, origin })
    check(accountPolicy.preset === 'self_hosted', 'policyStatus preset', 'self_hosted', accountPolicy.preset)
    check(Array.isArray(accountPolicy.rules) && accountPolicy.rules.length > 0, 'policyStatus rules listed', 'non-empty array', accountPolicy.rules?.length)
    const serverStatusRule = accountPolicy.rules.find((item) => item.rule === 'SpaceAdminsSeeServerStatus')
    const keyRingRule = accountPolicy.rules.find((item) => item.rule === 'KeyRingProtection')
    const toolConnectionsRule = accountPolicy.rules.find((item) => item.rule === 'AllowToolConnections')
    check(
        serverStatusRule?.setting === 'true' && serverStatusRule?.isEnforced === true,
        'policyStatus includes enforced SpaceAdminsSeeServerStatus',
        true,
    )
    check(
        keyRingRule?.setting === 'FilePermissions' && keyRingRule?.isEnforced === true,
        'policyStatus includes enforced KeyRingProtection',
        true,
    )
    check(
        toolConnectionsRule?.setting === 'true' && toolConnectionsRule?.isEnforced === true,
        'policyStatus includes enforced AllowToolConnections',
        true,
    )

    const scopedPolicy = await request('policyStatus', { ...scope, origin })
    check(
        scopedPolicy.preset === accountPolicy.preset && scopedPolicy.rules.length === accountPolicy.rules.length,
        'scoped policyStatus matches account policyStatus',
        true,
    )

    const status = await request('spaceStatus', { ...scope, origin })
    check(status.serverRowsShown === true, 'spaceStatus shows server rows on self_hosted', true, status.serverRowsShown)
    check(Array.isArray(status.rows) && status.rows.length > 0, 'spaceStatus rows listed', 'non-empty array', status.rows?.length)
    const dbRow = status.rows.find((row) => row.area === 'server' && row.name === 'Database')
    const migrationsRow = status.rows.find((row) => row.area === 'server' && row.name === 'Migrations')
    const keyRingRow = status.rows.find((row) => row.area === 'server' && row.name === 'Key ring')
    const modelRow = status.rows.find((row) => row.area === 'space' && row.name === 'Sample 1854 model')
    check(
        dbRow?.state === 'ok' && dbRow?.summary === 'Row isolation enforced.' && dbRow?.checkedAt === null,
        'spaceStatus Database row ok',
        true,
    )
    check(migrationsRow?.state === 'ok' && migrationsRow?.checkedAt === null, 'spaceStatus Migrations row ok', true)
    check(keyRingRow?.state === 'ok' && keyRingRow?.checkedAt === null, 'spaceStatus Key ring row ok', true)
    check(
        modelRow?.state === 'ok' && typeof modelRow?.checkedAt === 'string' && modelRow.checkedAt.length > 0,
        'spaceStatus space model connection row ok',
        true,
    )

    const serverOverride = await refuse(
        request('policyStatus', { account: scope.account, server: 'https://other.example' }),
        'policyStatus server override refused locally',
    )
    check(
        serverOverride instanceof SystemStatusProblem,
        'policyStatus server override threw SystemStatusProblem',
        true,
        serverOverride instanceof SystemStatusProblem,
    )
    await refuse(
        request('spaceStatus', { ...scope, origin: 'https://other.example' }),
        'spaceStatus foreign origin refused locally',
    )
    evidence.push(
        `verified policyStatus (${accountPolicy.preset}, ${accountPolicy.rules.length} rules) and spaceStatus (${status.rows.length} rows)`,
    )
}

async function exerciseExtensions(request, scope, { restored, files }) {
    const initial = await request('extensions', scope)
    check(Array.isArray(initial) && initial.length === 0, 'initial extensions list empty', 0, initial.length)

    const remoteErr = await refuse(
        request('previewExtension', { ...scope, url: 'https://other.example/sample-1854.extension.json' }),
        'remote extension URL preview refused locally',
    )
    check(
        remoteErr instanceof ExtensionProblem,
        'remote extension URL threw ExtensionProblem',
        true,
        remoteErr instanceof ExtensionProblem,
    )
    const badVersion = await refuse(
        request('previewExtension', { ...scope, package: '{"version":99}' }),
        'unsupported extension version preview refused locally',
    )
    check(
        badVersion instanceof ExtensionProblem,
        'unsupported extension version threw ExtensionProblem',
        true,
        badVersion instanceof ExtensionProblem,
    )

    // Stage a pre-import review on the second device transport to exercise the server's duplicate refusal too.
    const racingPreview = await restored('previewExtension', { ...scope, package: sampleExtensionPackage })
    check(
        racingPreview.packageId === sampleExtensionId &&
            racingPreview.alreadyInstalled === false &&
            racingPreview.canImport === true,
        'second transport pre-import extension preview ready',
        true,
    )

    const preview = await request('previewExtension', { ...scope, package: sampleExtensionPackage })
    check(typeof preview.reviewId === 'string' && preview.reviewId.length > 0, 'extension preview reviewId', 'review id')
    check(preview.packageId === sampleExtensionId, 'extension preview packageId', sampleExtensionId, preview.packageId)
    check(preview.name === sampleExtensionName, 'extension preview name', sampleExtensionName, preview.name)
    check(
        preview.description === sampleExtensionDescription,
        'extension preview description',
        sampleExtensionDescription,
        preview.description,
    )
    check(preview.alreadyInstalled === false, 'extension preview starts not installed', false, preview.alreadyInstalled)
    check(preview.canImport === true, 'extension preview allows import', true, preview.canImport)
    check(preview.connection === null, 'inert extension preview has no connection', null, preview.connection)
    check(
        preview.parts.settings.length === 0 &&
            preview.parts.themes.length === 0 &&
            preview.parts.rules.length === 1 &&
            preview.parts.rules[0]?.name === sampleExtensionRuleName &&
            preview.parts.rules[0]?.checkpoint === 'before_reply' &&
            preview.parts.rules[0]?.effect === 'block',
        'extension preview parts match inert sample rule',
        true,
    )
    check((await request('extensions', scope)).length === 0, 'extension preview stored nothing', 0)

    const unconfirmed = await refuse(
        request('importExtension', { ...scope, reviewId: preview.reviewId, confirmed: false }),
        'unconfirmed extension import refused locally',
    )
    check(
        unconfirmed instanceof ExtensionProblem,
        'unconfirmed extension import threw ExtensionProblem',
        true,
        unconfirmed instanceof ExtensionProblem,
    )
    const tampered = await refuse(
        request('importExtension', {
            ...scope,
            reviewId: preview.reviewId,
            confirmed: true,
            package: sampleExtensionPackage.replace(sampleExtensionName, 'Tampered sample extension'),
        }),
        'tampered extension import refused locally',
    )
    check(
        tampered instanceof ExtensionProblem,
        'tampered extension import threw ExtensionProblem',
        true,
        tampered instanceof ExtensionProblem,
    )
    check((await request('extensions', scope)).length === 0, 'refused extension imports stored nothing', 0)

    const imported = await request('importExtension', {
        ...scope,
        reviewId: preview.reviewId,
        confirmed: true,
        package: sampleExtensionPackage,
    })
    check(typeof imported.id === 'string' && imported.id.length > 0, 'imported extension id', 'uuid')
    check(imported.packageId === sampleExtensionId, 'imported extension packageId', sampleExtensionId, imported.packageId)
    check(imported.name === sampleExtensionName, 'imported extension name', sampleExtensionName, imported.name)
    check(
        imported.description === sampleExtensionDescription,
        'imported extension description',
        sampleExtensionDescription,
        imported.description,
    )
    check(
        typeof imported.installedAt === 'string' && imported.installedAt.length > 0,
        'imported extension installedAt',
        'timestamp',
    )
    check(imported.connection === null, 'imported inert extension has no connection', null, imported.connection)
    check(
        Object.keys(imported.filledSettings).length === 0,
        'imported inert extension has empty filledSettings',
        0,
        Object.keys(imported.filledSettings).length,
    )
    check(
        imported.parts.settings.length === 0 &&
            imported.parts.themes.length === 0 &&
            imported.parts.rules.length === 1 &&
            imported.parts.rules[0]?.name === sampleExtensionRuleName,
        'imported extension preserved inert rule part',
        true,
    )

    const replayed = await refuse(
        request('importExtension', { ...scope, reviewId: preview.reviewId, confirmed: true }),
        'single-use extension reviewId replay refused',
    )
    check(
        replayed instanceof ExtensionProblem,
        'single-use extension reviewId threw ExtensionProblem',
        true,
        replayed instanceof ExtensionProblem,
    )

    const listed = await request('extensions', scope)
    check(listed.length === 1, 'extensions list includes imported extension', 1, listed.length)
    check(
        listed[0]?.id === imported.id &&
            listed[0]?.packageId === sampleExtensionId &&
            listed[0]?.name === sampleExtensionName &&
            listed[0]?.connection === null &&
            listed[0]?.parts.rules.length === 1 &&
            listed[0]?.parts.rules[0]?.name === sampleExtensionRuleName,
        'listed extension matches imported summary',
        true,
    )

    files.queuePick(
        bytesHandle({
            localId: 'sample-1854-extension-file',
            name: sampleExtensionFile,
            bytes: new TextEncoder().encode(sampleExtensionPackage),
            contentType: 'application/json',
        }),
    )
    const dupPreview = await request('previewExtension', { ...scope, source: 'file' })
    check(dupPreview.packageId === sampleExtensionId, 'duplicate file preview packageId', sampleExtensionId, dupPreview.packageId)
    check(dupPreview.fileName === sampleExtensionFile, 'duplicate file preview fileName', sampleExtensionFile, dupPreview.fileName)
    check(dupPreview.alreadyInstalled === true, 'duplicate preview flags alreadyInstalled', true, dupPreview.alreadyInstalled)
    check(dupPreview.canImport === false, 'duplicate preview clears canImport', false, dupPreview.canImport)

    const localDuplicate = await refuse(
        request('importExtension', { ...scope, reviewId: dupPreview.reviewId, confirmed: true }),
        'duplicate extension import blocked locally after preview',
    )
    check(
        localDuplicate instanceof ExtensionProblem,
        'local duplicate extension import threw ExtensionProblem',
        true,
        localDuplicate instanceof ExtensionProblem,
    )
    await refuse(
        restored('importExtension', { ...scope, reviewId: racingPreview.reviewId, confirmed: true }),
        'server refused duplicate extension import',
        { status: 400 },
    )
    const afterDuplicates = await request('extensions', scope)
    check(
        afterDuplicates.length === 1 && afterDuplicates[0]?.id === imported.id,
        'duplicate handling kept single installed extension',
        true,
    )

    await refuse(
        request('removeExtension', { ...scope, extension: '00000000-0000-4000-8000-000000000004' }),
        'missing extension removal refused',
        { status: 404 },
    )
    const removed = await request('removeExtension', { ...scope, extension: imported.id })
    check(removed === undefined, 'removeExtension result', undefined, removed)
    const afterRemove = await request('extensions', scope)
    check(afterRemove.length === 0, 'extensions list empty after removal', 0, afterRemove.length)
    await refuse(
        request('removeExtension', { ...scope, extensionId: imported.id }),
        'repeat extension removal refused',
        { status: 404 },
    )
    const afterRemovePreview = await request('previewExtension', { ...scope, package: sampleExtensionPackage })
    check(
        afterRemovePreview.alreadyInstalled === false && afterRemovePreview.canImport === true,
        'extension preview reports not installed again after removal',
        true,
    )
    evidence.push(
        `verified inert extension ${sampleExtensionId} list, preview, confirmed import, duplicate handling, and removal (${imported.id})`,
    )
}

// Discovery only: an imported theme is offered to the space, and the account's look stays as it was.
async function exerciseSpaceThemes(request, scope) {
    const look = await request('appearance', scope)
    const noThemes = async (step) => {
        const themes = await request('spaceThemes', scope)
        check(Array.isArray(themes) && themes.length === 0, step, 0, themes.length)
    }
    await noThemes('space themes empty before theme import')

    const pack = JSON.stringify(sampleThemeExtension)
    const { id, name, intent } = sampleTheme
    const preview = await request('previewExtension', { ...scope, package: pack })
    check(
        preview.canImport === true &&
            preview.connection === null &&
            isDeepStrictEqual(preview.parts, { settings: [], themes: [{ id, name, intent }], rules: [] }),
        'theme extension preview holds only the sample theme',
        true,
    )
    await noThemes('space themes empty after theme preview')

    const imported = await request('importExtension', {
        ...scope,
        reviewId: preview.reviewId,
        confirmed: true,
        package: pack,
    })
    check(imported.connection === null, 'imported theme extension has no connection', null)
    const themes = await request('spaceThemes', scope)
    check(themes.length === 1, 'space themes offer the imported theme', 1, themes.length)
    check(themes[0].id === id && themes[0].name === name, 'space theme id and name', true)
    check(themes[0].source === sampleThemeExtension.name, 'space theme names its extension', true)
    // The server keeps the package as jsonb, which reorders object keys, so compare the JSON.
    check(isDeepStrictEqual(JSON.parse(themes[0].file), sampleTheme), 'space theme file is the imported theme', true)

    await request('removeExtension', { ...scope, extension: imported.id })
    await noThemes('space themes empty after theme extension removal')
    check((await request('extensions', scope)).length === 0, 'theme extension removed', 0)
    check(
        isDeepStrictEqual(await request('appearance', scope), look),
        'theme discovery left the account appearance unchanged',
        true,
    )
    evidence.push(`listed space theme ${id} from ${sampleThemeExtension.id} only while installed, never applied`)
}

async function exerciseBrowserSession({ origin, password, scope, connection, model, browser, browserRequest, preLoginXsrf }) {
    const person = await browserRequest('login', { address: origin, email: sampleEmail, password })
    check(person.account === sampleEmail, 'browser login account', sampleEmail, person.account)
    check(person.displayName === sampleName, 'browser login display name', sampleName, person.displayName)
    check(person.sessionOnly === false, 'browser login sessionOnly', false, person.sessionOnly)
    check(browser.calls.every((item) => item.path !== '/api/native/session'), 'browser never calls native session', true)
    check(browser.hasCookie('__Host-Drover.Session'), 'browser received session cookie', true)
    check(browser.isHttpOnly('__Host-Drover.Session'), 'session cookie is HttpOnly', true)
    check(browser.hasCookie('__Host-Drover.Known'), 'browser received known-browser cookie', true)
    check(browser.isHttpOnly('__Host-Drover.Known'), 'known-browser cookie is HttpOnly', true)
    check(browser.hasCookie('__Host-Drover.Antiforgery'), 'browser received antiforgery cookie', true)
    check(browser.isHttpOnly('__Host-Drover.Antiforgery'), 'browser antiforgery cookie is HttpOnly', true)
    check(browser.hasCookie('XSRF-TOKEN') && !browser.isHttpOnly('XSRF-TOKEN'), 'browser XSRF-TOKEN readable', true)

    const signInCall = [...browser.calls].reverse().find((item) => item.method === 'POST' && item.path === '/api/sign-in')
    const rotatedXsrfHash = browser.xsrfHash()
    check(Boolean(signInCall?.xsrfHash), 'browser sign-in sent X-XSRF-TOKEN', true)
    check(Boolean(rotatedXsrfHash) && rotatedXsrfHash !== signInCall.xsrfHash, 'browser login rotated XSRF-TOKEN', true)

    const resumed = await browserRequest('resume', { address: origin })
    check(resumed?.account === sampleEmail, 'browser cookie resume account', sampleEmail, resumed?.account)

    const listed = await browserRequest('connections', scope)
    check(listed.some((item) => item.id === connection), 'browser cookie read listed connection', true)

    const browserPolicy = await browserRequest('policyStatus', { account: scope.account, origin })
    check(
        browserPolicy.preset === 'self_hosted' && browserPolicy.rules.length > 0,
        'browser cookie read policyStatus',
        true,
    )
    const browserStatus = await browserRequest('spaceStatus', { ...scope, origin })
    check(
        browserStatus.serverRowsShown === true &&
            browserStatus.rows.some((row) => row.area === 'space' && row.name === 'Sample 1854 model' && row.state === 'ok'),
        'browser cookie read spaceStatus',
        true,
    )

    const probeUrl = `${origin}/api/spaces/${encodeURIComponent(scope.space)}/model-connections`
    const probeBody = JSON.stringify({
        name: 'Sample 1854 missing xsrf',
        kind: 'openai_compatible',
        baseUrl: model.baseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    const missingXsrf = await fetch(probeUrl, {
        method: 'POST',
        headers: {
            accept: 'application/json',
            'content-type': 'application/json',
            cookie: browser.cookieHeader(),
        },
        body: probeBody,
        redirect: 'manual',
    })
    check(missingXsrf.status === 400, 'browser write without X-XSRF-TOKEN refused', 400, missingXsrf.status)

    const staleXsrf = await fetch(probeUrl, {
        method: 'POST',
        headers: {
            accept: 'application/json',
            'content-type': 'application/json',
            cookie: browser.cookieHeader(),
            'x-xsrf-token': preLoginXsrf,
        },
        body: probeBody,
        redirect: 'manual',
    })
    check(staleXsrf.status === 400, 'browser write with stale pre-login X-XSRF-TOKEN refused', 400, staleXsrf.status)

    const created = await browserRequest('createModelConnection', {
        ...scope,
        name: 'Sample 1854 browser model',
        kind: 'openai_compatible',
        baseUrl: model.baseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    check(created.name === 'Sample 1854 browser model', 'browser cookie write created model connection', true)
    const tested = await browserRequest('testModelConnection', { ...scope, connection: created.id })
    check(tested.succeeded === true, 'browser cookie write tested model connection', true, tested.succeeded)
    await browserRequest('removeModelConnection', { ...scope, connection: created.id })

    const writeCalls = browser.calls.filter(
        (item) => item.path.startsWith(`/api/spaces/${scope.space}/model-connections`) && item.method !== 'GET',
    )
    check(writeCalls.length === 3, 'browser performed 3 mutating connection requests', 3, writeCalls.length)
    check(
        writeCalls.every((item) => item.xsrfHash === rotatedXsrfHash),
        'browser writes sent rotated X-XSRF-TOKEN',
        true,
    )

    const response = await browser.fetch(`${origin}/api/session`, { credentials: 'include', redirect: 'manual' })
    const { userId } = JSON.parse(await response.text())
    check(response.ok && Boolean(userId), 'browser session identifies the fixture owner', true)
    return { ownerId: userId, rotatedXsrfHash }
}

// Runs once the speech phase has used the same browser sign-in.
async function endBrowserSession({ origin, scope, browser, browserRequest, rotatedXsrfHash }) {
    await browserRequest('logout')
    const signOutCall = [...browser.calls].reverse().find((item) => item.method === 'POST' && item.path === '/api/sign-out')
    check(signOutCall?.xsrfHash === rotatedXsrfHash, 'browser sign-out sent rotated X-XSRF-TOKEN', true)
    check(browser.hasCookie('__Host-Drover.Session') === false, 'browser sign-out cleared session cookie', false, browser.hasCookie('__Host-Drover.Session'))

    const afterSignOut = await browserRequest('resume', { address: origin })
    check(afterSignOut === null, 'browser resume after sign-out', null, afterSignOut)
    await refuse(browserRequest('connections', scope), 'browser read after sign-out refused')

    check(
        browser.calls.every(
            (item) => item.credentials === 'include' && item.scriptCookie === null && item.scriptAuthorization === null,
        ),
        'browser transport used credentials include without script cookie or bearer',
        true,
    )
    evidence.push('verified browser-mode HttpOnly cookies, XSRF rotation, 400 antiforgery refusals, writes, and sign-out')
}

async function exerciseAutomation(request, scope, bot) {
    const target = { ...scope, bot: bot.id }
    const ruleOptions = await request('ruleOptions', target)
    check(typeof ruleOptions.writtenPatterns === 'boolean', 'rule options written patterns', 'boolean', ruleOptions.writtenPatterns)
    check(
        ruleOptions.sentenceRules === 'available' ||
            ruleOptions.sentenceRules === 'no_decision_model' ||
            ruleOptions.sentenceRules === 'turned_off',
        'rule options sentence offer',
        'available, no_decision_model, or turned_off',
        ruleOptions.sentenceRules,
    )
    const emptyRules = await request('rules', target)
    check(Array.isArray(emptyRules), 'rules list', 'array', emptyRules)
    evidence.push(`rule options offered ${ruleOptions.sentenceRules}; listed ${emptyRules.length} rules`)

    const draft = {
        name: sampleRule,
        enabled: true,
        checkpoint: 'before_reply',
        effect: 'block',
        conditions: [{ kind: 'text_contains', entries: [samplePhrase] }],
    }
    const draftTrial = await request('tryRules', {
        ...target,
        checkpoint: draft.checkpoint,
        text: `Contains ${samplePhrase}.`,
        draft,
    })
    check(draftTrial.effect === 'block', 'draft trial effect', 'block', draftTrial.effect)
    check(draftTrial.ruleName === sampleRule, 'draft trial rule name', sampleRule, draftTrial.ruleName)
    check(draftTrial.ruleId == null, 'draft trial unsaved', null, draftTrial.ruleId)
    check(Array.isArray(draftTrial.applied), 'draft trial applied', 'array', draftTrial.applied)
    check(draftTrial.catchesCommonForms === true, 'draft trial catches common forms', true, draftTrial.catchesCommonForms)
    const unsaved = await request('rules', target)
    check(unsaved.every((item) => item.name !== sampleRule), 'draft trial stored nothing', true)
    evidence.push('tried an unsaved sample rule draft without storing it')

    const createdRule = await request('createRule', { ...target, rule: draft })
    check(typeof createdRule.id === 'string' && createdRule.id.length > 0, 'created rule id', 'uuid', createdRule.id)
    check(createdRule.name === sampleRule, 'created rule name', sampleRule, createdRule.name)
    check(createdRule.enabled === true, 'created rule enabled', true, createdRule.enabled)
    check(createdRule.checkpoint === 'before_reply', 'created rule checkpoint', 'before_reply', createdRule.checkpoint)
    check(createdRule.effect === 'block', 'created rule effect', 'block', createdRule.effect)
    check(createdRule.inherited === false, 'created rule owned', false, createdRule.inherited)
    check(createdRule.allBots === false, 'created rule not space-wide', false, createdRule.allBots)
    check(createdRule.botId === bot.id, 'created rule bot', bot.id, createdRule.botId)
    check(
        Array.isArray(createdRule.conditions) && createdRule.conditions[0]?.kind === 'text_contains',
        'created rule condition',
        'text_contains',
        createdRule.conditions?.[0]?.kind,
    )
    check(Array.isArray(createdRule.notes), 'created rule notes', 'array', createdRule.notes)
    const listedRules = await request('rules', target)
    const listedRule = listedRules.find((item) => item.id === createdRule.id)
    check(Boolean(listedRule), 'listed created rule', createdRule.id)
    check(listedRule.name === sampleRule, 'listed rule name', sampleRule, listedRule.name)
    evidence.push(`created sample rule ${createdRule.id}`)

    const savedTrial = await request('tryRules', {
        ...target,
        checkpoint: 'before_reply',
        text: `Contains ${samplePhrase}.`,
    })
    check(savedTrial.effect === 'block', 'saved trial effect', 'block', savedTrial.effect)
    check(savedTrial.ruleId === createdRule.id, 'saved trial rule', createdRule.id, savedTrial.ruleId)
    check(savedTrial.ruleName === sampleRule, 'saved trial name', sampleRule, savedTrial.ruleName)
    const cleanTrial = await request('tryRules', {
        ...target,
        checkpoint: 'before_reply',
        text: 'Sample 1854 clean reply.',
    })
    check(cleanTrial.effect == null, 'clean sample applies no rule', null, cleanTrial.effect)
    evidence.push('dry-ran the saved sample rule against matching and clean text')

    const editedBody = {
        name: sampleRuleEdited,
        enabled: true,
        checkpoint: 'before_reply',
        effect: 'stop',
        conditions: [{ kind: 'text_contains', entries: [samplePhrase] }],
    }
    const updatedRule = await request('updateRule', { ...target, rule: editedBody, ruleId: createdRule.id })
    check(updatedRule.id === createdRule.id, 'updated rule id', createdRule.id, updatedRule.id)
    check(updatedRule.name === sampleRuleEdited, 'updated rule name', sampleRuleEdited, updatedRule.name)
    check(updatedRule.effect === 'stop', 'updated rule effect', 'stop', updatedRule.effect)
    const afterUpdate = (await request('rules', target)).find((item) => item.id === createdRule.id)
    check(afterUpdate?.name === sampleRuleEdited, 'reloaded updated rule', sampleRuleEdited, afterUpdate?.name)
    evidence.push('updated the sample rule through the editor body shape')

    const turnedOff = await request('enableRule', {
        ...target,
        rule: createdRule.id,
        enabled: false,
        reviewed: afterUpdate,
    })
    check(turnedOff.enabled === false, 'toggled rule off', false, turnedOff.enabled)
    const offTrial = await request('tryRules', {
        ...target,
        checkpoint: 'before_reply',
        text: `Contains ${samplePhrase}.`,
    })
    check(offTrial.effect == null, 'disabled rule skipped in trial', null, offTrial.effect)
    const turnedOn = await request('enableRule', {
        ...target,
        rule: createdRule.id,
        enabled: true,
        reviewed: turnedOff,
    })
    check(turnedOn.enabled === true, 'toggled rule on', true, turnedOn.enabled)
    evidence.push('turned the sample rule off and on')

    await refuse(request('createRule', { ...target, rule: { ...draft, name: '' } }), 'empty rule name refused')
    await refuse(
        request('tryRules', { ...target, checkpoint: 'whenever', text: 'Sample 1854' }),
        'unknown trial checkpoint refused',
    )
    await refuse(
        request('tryRules', { ...target, checkpoint: 'before_tool', tool: 'sample.write', json: '{not json' }),
        'invalid trial JSON refused',
    )
    await refuse(
        request('readRuleSentence', { ...target, sentence: 'Ask first.\nThen send.' }),
        'multiline sentence refused',
    )
    await refuse(
        request('enableRule', {
            ...target,
            rule: createdRule.id,
            enabled: false,
            reviewed: { ...turnedOn, name: 'Sample 1854 stale rule' },
        }),
        'stale rule toggle refused',
    )
    const stillOn = (await request('rules', target)).find((item) => item.id === createdRule.id)
    check(stillOn?.enabled === true, 'stale toggle left the rule on', true, stillOn?.enabled)
    await refuse(
        request('removeRule', { ...target, rule: '00000000-0000-4000-8000-000000000001' }),
        'missing rule removal refused',
    )
    evidence.push('refused empty, invalid, and stale sample rule writes')

    const removedRule = await request('removeRule', { ...target, rule: createdRule.id })
    check(removedRule === undefined, 'removed rule result', undefined, removedRule)
    const afterRemove = await request('rules', target)
    check(afterRemove.every((item) => item.id !== createdRule.id), 'removed rule gone from list', true)
    evidence.push('removed the sample rule')

    const zones = await request('timeZones', scope)
    check(Array.isArray(zones) && zones.length > 0, 'time zones listed', 'non-empty array', zones.length)
    check(zones.some((item) => item.id === 'UTC' && Number.isInteger(item.offsetMinutes)), 'UTC time zone', true)
    check(
        zones.some((item) => item.id === 'Europe/Berlin' && Number.isInteger(item.offsetMinutes)),
        'Berlin time zone',
        true,
    )
    const routineOptions = await request('routineOptions', target)
    check(typeof routineOptions.allowCalls === 'boolean', 'routine options allow calls', 'boolean', routineOptions.allowCalls)
    const emptyRoutines = await request('routines', target)
    check(Array.isArray(emptyRoutines), 'routines list', 'array', emptyRoutines)

    const checked = await request('checkRoutine', {
        ...target,
        cron: sampleCron,
        timeZone: 'UTC',
        enabled: false,
    })
    check(checked.problem == null, 'valid schedule check', null, checked.problem)
    check(Array.isArray(checked.next) && checked.next.length > 0, 'valid schedule next times', 'times', checked.next?.length)
    const badCron = await request('checkRoutine', {
        ...target,
        cron: '61 8 * * *',
        timeZone: 'UTC',
        enabled: false,
    })
    check(typeof badCron.problem === 'string' && badCron.problem.length > 0, 'invalid cron check problem', 'problem', badCron.problem)
    check(Array.isArray(badCron.next) && badCron.next.length === 0, 'invalid cron next times', 0, badCron.next?.length)
    const badZone = await request('checkRoutine', {
        ...target,
        cron: sampleCron,
        timeZone: 'Mars/Olympus',
        enabled: false,
    })
    check(typeof badZone.problem === 'string' && badZone.problem.length > 0, 'unknown zone check problem', 'problem', badZone.problem)
    evidence.push('checked a sample weekday schedule and refused invalid cron and zone')

    const createdRoutine = await request('createRoutine', {
        ...target,
        prompt: sampleRoutine,
        threadMode: 'same_thread',
        enabled: false,
        trigger: 'time',
        cron: sampleCron,
        timeZone: 'UTC',
    })
    check(typeof createdRoutine.id === 'string' && createdRoutine.id.length > 0, 'created routine id', 'uuid', createdRoutine.id)
    check(createdRoutine.prompt === sampleRoutine, 'created routine prompt', sampleRoutine, createdRoutine.prompt)
    check(createdRoutine.enabled === false, 'created routine stays off', false, createdRoutine.enabled)
    check(createdRoutine.trigger === 'time', 'created routine trigger', 'time', createdRoutine.trigger)
    check(createdRoutine.cron === sampleCron, 'created routine cron', sampleCron, createdRoutine.cron)
    check(createdRoutine.timeZone === 'UTC', 'created routine zone', 'UTC', createdRoutine.timeZone)
    check(createdRoutine.threadMode === 'same_thread', 'created routine thread mode', 'same_thread', createdRoutine.threadMode)
    check(createdRoutine.botId === bot.id, 'created routine bot', bot.id, createdRoutine.botId)
    check(createdRoutine.nextRunAt == null, 'disabled routine has no next run', null, createdRoutine.nextRunAt)
    check(!('callSecret' in createdRoutine), 'created time routine hides call secret', false, 'callSecret' in createdRoutine)
    const listedRoutines = await request('routines', target)
    const listedRoutine = listedRoutines.find((item) => item.id === createdRoutine.id)
    check(Boolean(listedRoutine), 'listed created routine', createdRoutine.id)
    check(listedRoutine.enabled === false, 'listed routine stays off', false, listedRoutine.enabled)
    const mine = await request('myRoutines', scope)
    check(mine.some((item) => item.id === createdRoutine.id && item.botId === bot.id), 'listed own sample routine', createdRoutine.id)
    evidence.push(`created disabled sample routine ${createdRoutine.id}`)

    const updatedRoutine = await request('updateRoutine', {
        ...target,
        routine: createdRoutine.id,
        reviewed: listedRoutine,
        prompt: sampleRoutineEdited,
        threadMode: 'same_thread',
        enabled: false,
        trigger: 'time',
        cron: sampleCronEdited,
        timeZone: 'Europe/Berlin',
    })
    check(updatedRoutine.id === createdRoutine.id, 'updated routine id', createdRoutine.id, updatedRoutine.id)
    check(updatedRoutine.prompt === sampleRoutineEdited, 'updated routine prompt', sampleRoutineEdited, updatedRoutine.prompt)
    check(updatedRoutine.timeZone === 'Europe/Berlin', 'updated routine zone', 'Europe/Berlin', updatedRoutine.timeZone)
    check(updatedRoutine.cron === sampleCronEdited, 'updated routine cron', sampleCronEdited, updatedRoutine.cron)
    check(updatedRoutine.enabled === false, 'updated routine stays off', false, updatedRoutine.enabled)
    check(updatedRoutine.nextRunAt == null, 'updated disabled routine has no next run', null, updatedRoutine.nextRunAt)
    const afterRoutineUpdate = (await request('routines', target)).find((item) => item.id === createdRoutine.id)
    check(afterRoutineUpdate?.timeZone === 'Europe/Berlin', 'reloaded routine zone', 'Europe/Berlin', afterRoutineUpdate?.timeZone)
    evidence.push('updated the disabled sample routine with a new time zone')

    await refuse(
        request('createRoutine', {
            ...target,
            prompt: '',
            threadMode: 'same_thread',
            enabled: false,
            trigger: 'time',
            cron: sampleCron,
            timeZone: 'UTC',
        }),
        'empty routine prompt refused',
    )
    await refuse(
        request('createRoutine', {
            ...target,
            prompt: sampleRoutine,
            threadMode: 'same_thread',
            enabled: false,
            trigger: 'time',
            cron: '0 0 30 2 *',
            timeZone: 'UTC',
        }),
        'impossible cron refused',
    )
    await refuse(
        request('updateRoutine', {
            ...target,
            routine: createdRoutine.id,
            reviewed: { ...afterRoutineUpdate, prompt: 'Sample 1854 stale routine' },
            prompt: sampleRoutineEdited,
            enabled: false,
            trigger: 'time',
            cron: sampleCronEdited,
            timeZone: 'Europe/Berlin',
        }),
        'stale routine update refused',
    )
    const stillOff = (await request('routines', target)).find((item) => item.id === createdRoutine.id)
    check(stillOff?.prompt === sampleRoutineEdited, 'stale update left the routine prompt', sampleRoutineEdited, stillOff?.prompt)
    check(stillOff?.enabled === false, 'stale update left the routine off', false, stillOff?.enabled)
    await refuse(
        request('removeRoutine', { ...target, routine: '00000000-0000-4000-8000-000000000001' }),
        'missing routine removal refused',
    )
    evidence.push('refused empty, impossible, and stale sample routine writes')

    const removedRoutine = await request('removeRoutine', { ...target, routine: createdRoutine.id })
    check(removedRoutine === undefined, 'removed routine result', undefined, removedRoutine)
    const afterRoutineRemove = await request('routines', target)
    check(afterRoutineRemove.every((item) => item.id !== createdRoutine.id), 'removed routine gone from list', true)
    const mineAfter = await request('myRoutines', scope)
    check(mineAfter.every((item) => item.id !== createdRoutine.id), 'removed routine gone from own list', true)
    evidence.push('removed the sample routine without enabling it or starting a run')
}

async function refuse(promise, step, { status, secrets = [] } = {}) {
    let caught
    try {
        await promise
    } catch (error) {
        caught = error
    }
    check(caught !== undefined, step, 'an error', 'the request succeeded')
    if (status !== undefined) {
        const observed = caught instanceof ApiError ? caught.status : undefined
        check(observed === status, `${step} status`, status, observed)
    }
    if (secrets.length > 0) {
        const text = caught instanceof Error ? `${caught.message}\n${caught.stack ?? ''}` : String(caught)
        for (const value of secrets) {
            check(!text.includes(value), `${step} hides secret`, true, !text.includes(value))
        }
    }
    return caught
}

async function exerciseEditor(request, scope, connection) {
    const connections = await request('connections', scope)
    check(connections.some(item => item.id === connection), 'listed sample connection', true)
    const catalog = await request('catalog', { ...scope, connection })
    check(catalog.some(item => item.model === sampleModelId), 'listed sample model', true)
    check(catalog.some(item => item.model === sampleAltModelId), 'listed alternate sample model', true)
    const policy = await request('approvals', scope)
    check(policy.levels.some(level => level.allowed), 'available approval level', true)
    const made = await request('makeBot', {
        ...scope, key: await request('newBot', scope), name: sampleBot,
        connection, model: sampleModelId, instructions: 'Sample initial instructions.',
    })
    const target = { ...scope, bot: made.summary.id }
    const { saved } = await request('definition', target)
    const instructions = 'Reply with the sample text only.'
    await request('updateBot', { ...target, saved, instructions })
    const reloaded = await request('definition', target)
    check(reloaded.instructions === instructions, 'saved instructions', instructions, reloaded.instructions)
    check(reloaded.modelConnectionId === connection, 'preserved connection', connection, reloaded.modelConnectionId)
    check(reloaded.model === sampleModelId, 'preserved model', sampleModelId, reloaded.model)
    evidence.push('created, edited and reloaded the sample bot through the shared client')
}

async function startPostgres(port, password) {
    // Named before it starts, so a container that Docker made and could not start is removed too.
    owned.container = `drover-1854-pg-${randomBytes(6).toString('hex')}`
    owned.starting = run(
        'docker',
        [
            'run',
            '-d',
            '--name',
            owned.container,
            '--tmpfs',
            '/var/lib/postgresql/data:rw,size=512m',
            '-e',
            'POSTGRES_PASSWORD',
            '-p',
            `127.0.0.1:${port}:5432`,
            postgresImage,
        ],
        { env: { ...process.env, POSTGRES_PASSWORD: password } },
    )
    await owned.starting
    const deadline = Date.now() + 60_000
    while (Date.now() < deadline) {
        // Over TCP: the image's own first-run setup answers on the socket before the real start.
        const ready = await run(
            'docker',
            ['exec', owned.container, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres'],
            { allowFail: true },
        )
        if (ready.code === 0) return
        await sleep(500)
    }
    throw new Error('The disposable PostgreSQL container did not become ready.')
}

function startProcess(args, env, logFile) {
    if (cleaning) throw new Error('The smoke is stopping.')
    const child = spawn(python(repository), ['-m', 'drover', ...args], {
        cwd: path.join(repository, 'backend'),
        env,
        stdio: ['ignore', 'pipe', 'pipe'],
    })
    owned.processes.push(child)
    child.on('error', () => {
        child.failedToStart = true
    })
    const write = (chunk) => {
        fs.appendFile(logFile, chunk).catch(() => {})
    }
    child.stdout.on('data', write)
    child.stderr.on('data', write)
    return child
}

async function waitForReady(origin, child) {
    const deadline = Date.now() + 180_000
    while (Date.now() < deadline) {
        if (stopped(child)) {
            throw new Error('The Drover server exited before it was ready.')
        }
        try {
            const response = await fetch(`${origin}/health/ready`)
            if (response.ok) return
        } catch {
            // The server is still starting.
        }
        await sleep(500)
    }
    throw new Error('The Drover server did not become ready.')
}

async function waitForSetupCode(logFile) {
    const deadline = Date.now() + 30_000
    while (Date.now() < deadline) {
        const text = await fs.readFile(logFile, 'utf8').catch(() => '')
        const match = text.match(/setup code ([A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4})/)
        if (match) return match[1]
        await sleep(250)
    }
    throw new Error(`The server log did not print a setup code.`)
}

function cleanup() {
    cleaning ??= removeOwned()
    return cleaning
}

async function removeOwned() {
    await Promise.all(owned.processes.map(stopProcess))
    if (owned.model) await owned.model.close().catch(() => {})
    if (owned.speech) await owned.speech.close().catch(() => {})
    if (owned.container) {
        // Docker may still be making it when a signal arrives.
        await owned.starting?.catch(() => {})
        await run('docker', ['rm', '-f', '-v', owned.container], { allowFail: true })
    }
    if (owned.work) await fs.rm(owned.work, { recursive: true, force: true }).catch(() => {})
}

async function stopProcess(child) {
    if (stopped(child)) return
    child.kill('SIGTERM')
    await waitExit(child, 10_000)
    if (stopped(child)) return
    child.kill('SIGKILL')
    await waitExit(child, 5_000)
}

async function exerciseMappedActions(request, scope, { bot, thread, connection, history, files }) {
    const user = history.messages.find((message) => message.role === 'user' && message.text === sampleHello)
    const reply = history.messages.find((message) => message.role === 'assistant' && message.text === sampleReply)
    check(Boolean(user?.id), 'history user message id', 'uuid', user?.id)
    check(Boolean(reply?.id), 'history reply message id', 'uuid', reply?.id)
    check(user.owned === true, 'history user message owned', true, user.owned)
    check(reply.owned === true, 'history reply owned', true, reply.owned)

    const found = await request('search', { ...scope, query: 'hello' })
    check(Array.isArray(found.hits), 'search hits', 'array', found.hits)
    const helloHit = found.hits.find((hit) => hit.messageId === user.id)
    check(Boolean(helloHit), 'search found sample hello', user.id, found.hits.map((hit) => hit.messageId).join(', ') || '(none)')
    check(helloHit.threadId === thread.id, 'search hit thread', thread.id, helloHit.threadId)
    check(helloHit.botId === bot.id, 'search hit bot', bot.id, helloHit.botId)
    check(helloHit.botName === sampleBot, 'search hit bot name', sampleBot, helloHit.botName)
    check(typeof helloHit.snippet === 'string', 'search hit snippet', 'string', helloHit.snippet)
    check(helloHit.inMainConversation === true, 'search hit main conversation', true, helloHit.inMainConversation)
    evidence.push(`search found sample hello in ${helloHit.snippet}`)

    const reacted = await request('react', { ...scope, thread: thread.id, message: reply.id, reaction: 'love' })
    const love = reacted.find((item) => item.key === 'love')
    check(love?.count === 1, 'reaction count', 1, love?.count)
    check(love?.mine === true, 'reaction mine', true, love?.mine)
    const listedReactions = await request('reactions', { ...scope, thread: thread.id, message: reply.id })
    check(listedReactions.some((item) => item.key === 'love' && item.mine === true), 'listed love reaction', true)
    const clearedReactions = await request('react', {
        ...scope,
        thread: thread.id,
        message: reply.id,
        reaction: 'love',
        remove: true,
    })
    check(clearedReactions.every((item) => item.key !== 'love' || item.mine !== true), 'removed love reaction', true)
    evidence.push('reacted to the sample reply and removed the reaction')

    const receipt = await request('export', { ...scope, thread: thread.id, format: 'markdown' })
    check(typeof receipt === 'string' && receipt.startsWith('Saved '), 'export receipt', 'Saved …', receipt)
    check(receipt.includes(sampleHello) === false, 'export receipt hides conversation text', false, receipt.includes(sampleHello))
    check(files.saved.length === 1, 'export saved one file', 1, files.saved.length)
    const exported = new TextDecoder().decode(files.saved[0].bytes)
    check(exported.includes(sampleHello), 'export file has sample hello', sampleHello, exported.includes(sampleHello))
    check(exported.includes(sampleReply), 'export file has sample reply', sampleReply, exported.includes(sampleReply))
    evidence.push(`exported the main thread as ${files.saved[0].name}`)

    const models = await request('models', { ...scope, thread: thread.id })
    check(models.botModel === sampleModelId, 'conversation bot model', sampleModelId, models.botModel)
    check(typeof models.botModelName === 'string' && models.botModelName.length > 0, 'conversation bot model name', 'name')
    check(models.models.some((item) => item.model === sampleAltModelId), 'conversation lists alternate model', true)
    check(models.chosen == null, 'conversation starts on the bot model', null, models.chosen)
    const overridden = await request('choose', {
        ...scope,
        thread: thread.id,
        model: sampleAltModelId,
        connection,
    })
    check(overridden.chosen === sampleAltModelId, 'model override', sampleAltModelId, overridden.chosen)
    check(overridden.chosenConnectionId === connection, 'model override connection', connection, overridden.chosenConnectionId)
    const cleared = await request('choose', { ...scope, thread: thread.id })
    check(cleared.chosen == null, 'cleared model override', null, cleared.chosen)
    check(cleared.botModel === sampleModelId, 'cleared override follows bot', sampleModelId, cleared.botModel)
    evidence.push('overrode the conversation model and returned it to the bot')

    const rewritten = await request('rewrite', {
        ...scope,
        thread: thread.id,
        message: reply.id,
        text: sampleRewrite,
        was: sampleReply,
    })
    check(rewritten.id === reply.id, 'rewrite kept reply id', reply.id, rewritten.id)
    check(rewritten.text === sampleRewrite, 'rewrite text', sampleRewrite, rewritten.text)
    check(rewritten.edited === true, 'rewrite marked edited', true, rewritten.edited)
    check(rewritten.owned === true, 'rewrite kept owned reply', true, rewritten.owned)
    evidence.push('rewrote the sample reply in place')

    const resent = await request('resend', { ...scope, thread: thread.id, message: user.id, text: sampleEdited })
    check(typeof resent === 'string' && resent.length > 0, 'resend returned a run', 'run id', resent)
    await watchRun(request, scope, resent, 'completed', 'resend run')
    const afterEdit = await request('history', { ...scope, thread: thread.id })
    const editedTexts = afterEdit.messages.map((message) => message.text)
    check(editedTexts.includes(sampleEdited), 'history has edited hello', sampleEdited, editedTexts.join(' | '))
    check(editedTexts.includes(sampleReply), 'history has reply after resend', sampleReply, editedTexts.join(' | '))
    evidence.push('edited the sample hello and waited for the new reply')

    const created = await request('createProject', {
        ...scope,
        name: sampleProject,
        description: 'Sample 1854 project description',
        instructions: 'Sample 1854 project instructions',
        botIds: [bot.id],
    })
    check(created.name === sampleProject, 'created project name', sampleProject, created.name)
    check(created.description === 'Sample 1854 project description', 'created project description', 'Sample 1854 project description', created.description)
    check(created.instructions === 'Sample 1854 project instructions', 'created project instructions', 'Sample 1854 project instructions', created.instructions)
    check(Array.isArray(created.botIds) && created.botIds.includes(bot.id), 'created project bot scope', bot.id, created.botIds)
    const listedProjects = await request('projects', scope)
    check(listedProjects.some((item) => item.id === created.id), 'listed created project', created.id)
    const loaded = await request('getProject', { ...scope, project: created.id })
    check(loaded.id === created.id, 'loaded project id', created.id, loaded.id)
    const editedProject = await request('editProject', {
        ...scope,
        project: created.id,
        name: sampleProjectEdited,
        description: 'Sample 1854 edited description',
        instructions: 'Sample 1854 edited instructions',
        botIds: [bot.id],
    })
    check(editedProject.name === sampleProjectEdited, 'edited project name', sampleProjectEdited, editedProject.name)
    check(editedProject.description === 'Sample 1854 edited description', 'edited project description', 'Sample 1854 edited description', editedProject.description)
    const openedScope = await request('editProject', { ...scope, project: created.id, botIds: [] })
    check(openedScope.botIds == null, 'cleared project bot scope', null, openedScope.botIds)
    const rescoped = await request('editProject', { ...scope, project: created.id, botIds: [bot.id] })
    check(Array.isArray(rescoped.botIds) && rescoped.botIds.includes(bot.id), 'restored project bot scope', bot.id, rescoped.botIds)
    const emptyFiles = await request('projectFiles', { ...scope, project: created.id })
    check(Array.isArray(emptyFiles) && emptyFiles.length === 0, 'empty project files', 0, emptyFiles.length)
    evidence.push(`created and edited ${sampleProjectEdited} with bot scope`)

    const other = await request('createProject', { ...scope, name: sampleProjectOther })
    check(other.name === sampleProjectOther, 'second project name', sampleProjectOther, other.name)
    check(other.botIds == null, 'unscoped second project', null, other.botIds)

    const projectThread = await request('create', {
        ...scope,
        bot: bot.id,
        name: sampleSide,
        project: created.id,
    })
    check(projectThread.isMain === false, 'project thread is side chat', false, projectThread.isMain)
    check(projectThread.botId === bot.id, 'project thread bot', bot.id, projectThread.botId)
    check(projectThread.projectId === created.id, 'project thread project', created.id, projectThread.projectId)
    check(projectThread.title === sampleSide, 'project thread title', sampleSide, projectThread.title)
    const filed = await request('project', { ...scope, project: created.id })
    check(filed.some((item) => item.id === projectThread.id), 'project lists created thread', projectThread.id)
    const moved = await request('move', { ...scope, thread: projectThread.id, project: other.id })
    check(moved.id === projectThread.id, 'moved thread id', projectThread.id, moved.id)
    check(moved.projectId === other.id, 'moved thread project', other.id, moved.projectId)
    const afterMove = await request('thread', { ...scope, thread: projectThread.id })
    check(afterMove.projectId === other.id, 'reloaded moved thread project', other.id, afterMove.projectId)
    const vacated = await request('project', { ...scope, project: created.id })
    check(vacated.every((item) => item.id !== projectThread.id), 'original project no longer lists thread', true)
    const unfiled = await request('move', { ...scope, thread: projectThread.id, project: null })
    check(unfiled.projectId == null, 'moved thread out of projects', null, unfiled.projectId)
    evidence.push('created a project thread, moved it, and filed it out again')

    await exerciseProjectFilesAndRemoval(request, scope, {
        bot,
        project: created,
        other,
        projectThread,
        files,
    })

    const retryThread = await request('create', { ...scope, bot: bot.id, name: sampleRetryChat })
    owned.model.refuseFailPrompt = true
    const failedSend = await request('send', { ...scope, thread: retryThread.id, text: sampleFailPrompt })
    check(typeof failedSend.run === 'string' && failedSend.run.length > 0, 'failed send returned a run', 'run id', failedSend.run)
    await watchRun(request, scope, failedSend.run, 'failed', 'failed sample run')
    owned.model.refuseFailPrompt = false
    const retried = await request('retryRun', { ...scope, run: failedSend.run })
    check(typeof retried.id === 'string' && retried.id.length > 0, 'retry run id', 'run id', retried.id)
    check(retried.threadId === retryThread.id, 'retry thread', retryThread.id, retried.threadId)
    check(retried.botId === bot.id, 'retry bot', bot.id, retried.botId)
    check(typeof retried.status === 'string' && retried.status.length > 0, 'retry status', 'status', retried.status)
    check(Number.isInteger(retried.attempt), 'retry attempt', 'integer', retried.attempt)
    await watchRun(request, scope, retried.id, 'completed', 'retried sample run')
    const retryHistory = await request('history', { ...scope, thread: retryThread.id })
    const retryTexts = retryHistory.messages.map((message) => message.text)
    check(retryTexts.includes(sampleFailPrompt), 'retry history has fail prompt', sampleFailPrompt, retryTexts.join(' | '))
    check(retryTexts.includes(sampleReply), 'retry history has sample reply', sampleReply, retryTexts.join(' | '))
    evidence.push('retried a labeled failed run and received the sample reply')
}

async function exerciseProjectFilesAndRemoval(request, scope, { bot, project, other, projectThread, files }) {
    files.queuePick(
        bytesHandle({
            localId: 'sample-1854-project-file-1',
            name: sampleProjectFile,
            bytes: sampleProjectBytes,
            contentType: 'application/octet-stream',
        }),
    )
    const uploaded = await request('uploadProjectFile', { ...scope, project: project.id })
    check(
        files.pickRequests.at(-1)?.purpose === 'project',
        'project upload requested project picker',
        'project',
        files.pickRequests.at(-1)?.purpose,
    )
    check(typeof uploaded?.file?.id === 'string' && uploaded.file.id.length > 0, 'uploaded project file id', 'uuid')
    check(uploaded.file.name === sampleProjectFile, 'uploaded project file name', sampleProjectFile, uploaded.file.name)
    check(
        uploaded.file.size === sampleProjectBytes.byteLength,
        'uploaded project file size',
        sampleProjectBytes.byteLength,
        uploaded.file.size,
    )
    check(
        uploaded.file.contentType === 'application/octet-stream',
        'uploaded project file content type',
        'application/octet-stream',
        uploaded.file.contentType,
    )
    check(uploaded.file.kind === 'other', 'uploaded project file kind', 'other', uploaded.file.kind)
    check(
        typeof uploaded.uploadedAt === 'string' && uploaded.uploadedAt.length > 0,
        'uploaded project file timestamp',
        'timestamp',
    )

    const listedFiles = await request('projectFiles', { ...scope, project: project.id })
    check(
        listedFiles.some(
            (item) =>
                item.file.id === uploaded.file.id &&
                item.file.name === sampleProjectFile &&
                item.file.size === sampleProjectBytes.byteLength,
        ),
        'project files listed uploaded file',
        true,
    )

    const savedBefore = files.saved.length
    const receipt = await request('downloadProjectFile', {
        ...scope,
        project: project.id,
        file: uploaded.file.id,
    })
    check(receipt.projectId === project.id, 'project download receipt project', project.id, receipt.projectId)
    check(receipt.fileId === uploaded.file.id, 'project download receipt file', uploaded.file.id, receipt.fileId)
    check(receipt.name === sampleProjectFile, 'project download receipt name', sampleProjectFile, receipt.name)
    check(
        receipt.contentType === 'application/octet-stream',
        'project download receipt content type',
        'application/octet-stream',
        receipt.contentType,
    )
    check(
        receipt.size === sampleProjectBytes.byteLength,
        'project download receipt size',
        sampleProjectBytes.byteLength,
        receipt.size,
    )
    check(
        receipt.receipt === `Saved ${sampleProjectFile}.`,
        'project download receipt message',
        `Saved ${sampleProjectFile}.`,
        receipt.receipt,
    )
    check(!('bytes' in receipt), 'project download receipt omits raw bytes', true)
    check(files.saved.length === savedBefore + 1, 'project download saved through host', savedBefore + 1, files.saved.length)
    const saved = files.saved[savedBefore]
    check(saved.name === sampleProjectFile, 'saved project file name', sampleProjectFile, saved.name)
    check(
        saved.contentType === 'application/octet-stream',
        'saved project file content type',
        'application/octet-stream',
        saved.contentType,
    )
    check(sameBytes(saved.bytes, sampleProjectBytes), 'saved project file bytes match upload exactly', true)
    evidence.push(`uploaded and downloaded ${sampleProjectFile} (${sampleProjectBytes.byteLength} exact bytes) through fake host save`)

    const unconfirmedFile = await refuse(
        request('removeProjectFile', { ...scope, project: project.id, file: uploaded.file.id }),
        'unconfirmed project file removal refused',
    )
    check(
        unconfirmedFile instanceof ProjectProblem,
        'unconfirmed project file removal refused locally',
        true,
        unconfirmedFile instanceof ProjectProblem,
    )
    const falseConfirmedFile = await refuse(
        request('removeProjectFile', { ...scope, project: project.id, file: uploaded.file.id, confirmed: false }),
        'false-confirmed project file removal refused',
    )
    check(
        falseConfirmedFile instanceof ProjectProblem,
        'false-confirmed project file removal refused locally',
        true,
        falseConfirmedFile instanceof ProjectProblem,
    )
    const afterUnconfirmedFile = await request('projectFiles', { ...scope, project: project.id })
    check(
        afterUnconfirmedFile.some((item) => item.file.id === uploaded.file.id),
        'unconfirmed file removal kept project file',
        true,
    )

    const removedFile = await request('removeProjectFile', {
        ...scope,
        project: project.id,
        file: uploaded.file.id,
        confirmed: true,
    })
    check(removedFile.projectId === project.id, 'removed project file project', project.id, removedFile.projectId)
    check(removedFile.fileId === uploaded.file.id, 'removed project file id', uploaded.file.id, removedFile.fileId)
    check(removedFile.removed === true, 'removed project file flag', true, removedFile.removed)
    const afterFileRemove = await request('projectFiles', { ...scope, project: project.id })
    check(afterFileRemove.every((item) => item.file.id !== uploaded.file.id), 'removed project file gone from list', true)
    const savedBeforeMissing = files.saved.length
    await refuse(
        request('downloadProjectFile', { ...scope, project: project.id, file: uploaded.file.id }),
        'download removed project file refused',
        { status: 404 },
    )
    check(
        files.saved.length === savedBeforeMissing,
        'refused project download saved nothing',
        savedBeforeMissing,
        files.saved.length,
    )
    await refuse(
        request('removeProjectFile', { ...scope, project: project.id, file: uploaded.file.id, confirmed: true }),
        'repeat project file removal refused',
        { status: 404 },
    )
    evidence.push(`refused unconfirmed project file removal and confirmed removal of ${uploaded.file.id}`)

    const refiled = await request('move', { ...scope, thread: projectThread.id, project: project.id })
    check(refiled.projectId === project.id, 'refiled thread into project before removal', project.id, refiled.projectId)
    const projectSent = await request('send', { ...scope, thread: projectThread.id, text: sampleProjectPrompt })
    check(typeof projectSent.run === 'string' && projectSent.run.length > 0, 'project thread send returned a run', 'run id')
    await watchRun(request, scope, projectSent.run, 'completed', 'project thread run')

    files.queuePick(
        bytesHandle({
            localId: 'sample-1854-project-file-2',
            name: sampleProjectCleanupFile,
            bytes: sampleProjectCleanupBytes,
            contentType: 'text/plain',
        }),
    )
    const cleanupFile = await request('uploadProjectFile', { ...scope, project: project.id })
    check(
        cleanupFile.file.name === sampleProjectCleanupFile && cleanupFile.file.kind === 'text',
        'uploaded second project file before project removal',
        true,
    )

    const unconfirmedProject = await refuse(
        request('removeProject', { ...scope, project: project.id }),
        'unconfirmed project removal refused',
    )
    check(
        unconfirmedProject instanceof ProjectProblem,
        'unconfirmed project removal refused locally',
        true,
        unconfirmedProject instanceof ProjectProblem,
    )
    const falseConfirmedProject = await refuse(
        request('removeProject', { ...scope, project: project.id, confirmed: false }),
        'false-confirmed project removal refused',
    )
    check(
        falseConfirmedProject instanceof ProjectProblem,
        'false-confirmed project removal refused locally',
        true,
        falseConfirmedProject instanceof ProjectProblem,
    )
    const stillThere = await request('getProject', { ...scope, project: project.id })
    check(stillThere.id === project.id, 'unconfirmed project removal kept project', project.id, stillThere.id)
    const stillHasFile = await request('projectFiles', { ...scope, project: project.id })
    check(
        stillHasFile.some((item) => item.file.id === cleanupFile.file.id),
        'unconfirmed project removal kept project file',
        true,
    )
    const stillAttached = await request('thread', { ...scope, thread: projectThread.id })
    check(stillAttached.projectId === project.id, 'unconfirmed project removal kept thread attached', project.id, stillAttached.projectId)

    const removedProject = await request('removeProject', { ...scope, project: project.id, confirmed: true })
    check(removedProject.projectId === project.id, 'removed project id', project.id, removedProject.projectId)
    check(removedProject.removed === true, 'removed project flag', true, removedProject.removed)

    const remainingProjects = await request('projects', scope)
    check(remainingProjects.every((item) => item.id !== project.id), 'removed project gone from list', true)
    check(remainingProjects.some((item) => item.id === other.id), 'other project kept after removal', true)
    await refuse(
        request('getProject', { ...scope, project: project.id }),
        'removed project lookup refused',
        { status: 404 },
    )
    await refuse(
        request('projectFiles', { ...scope, project: project.id }),
        'removed project files list refused',
        { status: 404 },
    )
    await refuse(
        request('downloadProjectFile', { ...scope, project: project.id, file: cleanupFile.file.id }),
        'download file from removed project refused',
        { status: 404 },
    )
    await refuse(
        request('removeProject', { ...scope, project: project.id, confirmed: true }),
        'repeat project removal refused',
        { status: 404 },
    )

    const retained = await request('thread', { ...scope, thread: projectThread.id })
    check(retained.id === projectThread.id, 'retained conversation id', projectThread.id, retained.id)
    check(retained.projectId == null, 'retained conversation detached from removed project', null, retained.projectId)
    check(retained.title === sampleSide, 'retained conversation kept title', sampleSide, retained.title)
    check(retained.botId === bot.id, 'retained conversation kept bot', bot.id, retained.botId)
    const inboxAfterRemoval = await request('inbox', scope)
    const retainedInbox = inboxAfterRemoval.find((item) => item.id === projectThread.id)
    check(Boolean(retainedInbox), 'retained conversation stays in inbox', projectThread.id)
    check(retainedInbox?.projectId == null, 'retained inbox conversation has no project', null, retainedInbox?.projectId)
    const retainedHistory = await request('history', { ...scope, thread: projectThread.id })
    const retainedTexts = retainedHistory.messages.map((message) => message.text)
    check(retainedHistory.summary.projectId == null, 'retained history summary detached', null, retainedHistory.summary.projectId)
    check(retainedTexts.includes(sampleProjectPrompt), 'retained conversation kept user message', sampleProjectPrompt)
    check(retainedTexts.includes(sampleReply), 'retained conversation kept sample reply', sampleReply)
    evidence.push(
        `refused unconfirmed project removal, confirmed removal of ${project.id}, and verified detached conversation ${projectThread.id} retained its messages`,
    )
}

function sameBytes(actual, expected) {
    if (!(actual instanceof Uint8Array) || actual.byteLength !== expected.byteLength) return false
    for (let index = 0; index < expected.byteLength; index += 1) {
        if (actual[index] !== expected[index]) return false
    }
    return true
}

function sameStrings(actual, expected) {
    return (
        Array.isArray(actual) &&
        actual.length === expected.length &&
        expected.every((item, index) => actual[index] === item)
    )
}

function sameStringSet(actual, expected) {
    if (!Array.isArray(actual) || actual.length !== expected.length) return false
    const left = [...actual].sort()
    const right = [...expected].sort()
    return right.every((item, index) => left[index] === item)
}

async function watchRun(request, scope, run, status, step) {
    subscription += 1
    const live = []
    const watched = await withTimeout(
        request('watch', { ...scope, run, subscription }, (activity) => {
            live.push(activity)
        }),
        60_000,
        step,
    )
    check(watched.status === status, `${step} status`, status, watched.status)
    return { watched, live }
}

function printMatrix() {
    console.log('Smoke matrix:')
    for (const row of matrix) console.log(`- ${row.ok ? 'pass' : 'fail'}: ${row.step}`)
}

function check(ok, step, expected, observed) {
    matrix.push({ step, ok: Boolean(ok) })
    if (ok) return
    // Response bodies and string values can contain setup codes or session tokens.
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

function withTimeout(promise, ms, step) {
    let timer
    const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(`${step} did not finish within ${ms} ms`)), ms)
    })
    return Promise.race([promise, timeout]).finally(() => clearTimeout(timer))
}
