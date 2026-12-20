// Disposable Android live-mode smoke. Starts its own PostgreSQL, sample model,
// and Python server and worker, then drives createAndroidEntryTransport({ live: true })
// through the Android HTTP and storage ports. Cleans up only those resources.
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createApiTransport } from '../src/actions.ts'
import { memoryStore, originKey, refreshKey } from '../src/session.ts'
import { androidStorage, createAndroidHttpPort, liveAndroidTransport } from '../tests/helpers/androidLiveHarness.mjs'
import { sampleModelId, sampleReply, startSampleModel } from './model.mjs'
import { databaseSettings, postgresImage, python, servingSettings, writeKeys } from './python-server.mjs'

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const sampleEmail = 'sample.1840@example.test'
const sampleName = 'Sample 1840'
const sampleBot = 'Sample bot 1840'
const sampleHello = 'Sample 1840 hello'
const reservedPort = 8080

const owned = {
    work: null,
    container: null,
    starting: null,
    processes: [],
    model: null,
}

const evidence = []
let cleaning = null

for (const signal of ['SIGINT', 'SIGTERM']) {
    process.once(signal, () => {
        void cleanup().finally(() => process.exit(1))
    })
}

try {
    await main()
    console.log('Android live chat smoke passed.')
    for (const line of evidence) console.log(`- ${line}`)
} catch (error) {
    console.error(error instanceof Error ? error.stack ?? error.message : error)
    process.exitCode = 1
} finally {
    await cleanup()
}

async function main() {
    await fs.access(python(repository)).catch(() => {
        throw new Error('No Python environment. Run uv sync --locked in backend/, or set DROVER_SMOKE_PYTHON.')
    })
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1840-'))
    await fs.chmod(owned.work, 0o700)
    const keys = path.join(owned.work, 'keys')
    const files = path.join(owned.work, 'files')
    await fs.mkdir(files, { mode: 0o700 })
    await writeKeys(keys)

    const pgPort = await freePort()
    const serverPort = await freePort(new Set([pgPort]))
    const passwords = { superuser: secret(), owner: secret(), app: secret() }
    const samplePassword = `Sample-1840-${secret()}`

    await startPostgres(pgPort, passwords.superuser)
    owned.model = await startSampleModel()
    const origin = `http://127.0.0.1:${serverPort}`
    assertLoopbackOrigin(origin)

    const serverLog = path.join(owned.work, 'server.log')
    const workerLog = path.join(owned.work, 'worker.log')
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
    const worker = startProcess(['--worker'], serving, workerLog)

    const setupCode = await waitForSetupCode(serverLog)
    const connection = await bootstrapSampleSpace(origin, setupCode, samplePassword, owned.model.baseUrl)

    const storage = androidStorage()
    const request = liveAndroidTransport(storage, createAndroidHttpPort({ chunkBytes: 24 }))
    await assertRefusesCleartextRemote(request, samplePassword)
    evidence.push('refused non-loopback HTTP origin before sign-in')

    const person = await request('login', { address: origin, email: sampleEmail, password: samplePassword })
    check(person.account === sampleEmail, 'login account', sampleEmail)
    check(person.displayName === sampleName, 'login display name', sampleName)
    check(person.sessionOnly === false, 'login stored a device session', false, person.sessionOnly)
    check(Array.isArray(person.spaces) && person.spaces.length === 1, 'login space count', 1, person.spaces?.length)
    check((await storage.get(refreshKey(origin))) != null, 'refresh token stored', 'a token')
    const space = person.spaces[0].id
    const scope = { account: person.account, space }
    evidence.push(`signed in as ${person.displayName} <${person.account}>`)

    const restarted = liveAndroidTransport(storage, createAndroidHttpPort({ chunkBytes: 24 }))
    const address = await restarted('address')
    check(address === origin, 'restored origin', origin)
    const again = await restarted('resume', { address })
    check(again?.account === sampleEmail, 'session restore account', sampleEmail)
    evidence.push('cold restart restored the sample account from the Android storage port')

    const made = await restarted('makeBot', {
        ...scope,
        key: await restarted('newBot', scope),
        name: sampleBot,
        connection,
        model: sampleModelId,
        instructions: 'Reply with the sample text only.',
    })
    const bot = made.summary.id
    evidence.push(`created sample bot ${bot}`)

    const opened = await restarted('open', { ...scope, bot })
    check(opened.isMain === true, 'opened thread is main', true, opened.isMain)
    const sent = await restarted('send', { ...scope, thread: opened.id, text: sampleHello })
    check(sent.message.text === sampleHello, 'sent text', sampleHello)
    check(typeof sent.run === 'string' && sent.run.length > 0, 'send returned a run', 'run id')
    evidence.push(`sent ${sampleHello} as run ${sent.run}`)

    const live = []
    const watched = await withTimeout(
        restarted('watch', { ...scope, run: sent.run, subscription: 1 }, (activity) => {
            live.push(activity)
        }),
        60_000,
        'run stream',
    )
    check(watched.status === 'completed', 'run status', 'completed')
    const liveText = live.map((item) => item.text).find((text) => text.includes(sampleReply)) ?? live.at(-1)?.text
    check(typeof liveText === 'string' && liveText.includes(sampleReply), 'streamed reply', sampleReply)
    evidence.push(`run stream completed with ${sampleReply}`)

    const history = await restarted('history', { ...scope, thread: opened.id })
    const texts = history.messages.map((message) => message.text)
    check(texts.includes(sampleHello), 'history has sample hello', sampleHello)
    check(texts.includes(sampleReply), 'history has sample reply', sampleReply)
    evidence.push(`history after send: ${texts.join(' | ')}`)

    await restarted('logout')
    check((await storage.get(refreshKey(origin))) == null, 'refresh token cleared', 'missing')
    check((await storage.get(originKey())) == null, 'origin cleared', 'missing')
    const after = liveAndroidTransport(storage, createAndroidHttpPort())
    const gone = await after('resume', { address: origin })
    check(gone == null, 'restore after sign-out', null)
    check(!stopped(server) && !stopped(worker), 'Python API and worker stayed running', true)
    evidence.push('sign-out cleared the Android storage port')
}

async function assertRefusesCleartextRemote(request, password) {
    let caught
    try {
        await request('login', { address: 'http://example.test', email: sampleEmail, password })
    } catch (error) {
        caught = error
    }
    const message = caught instanceof Error ? caught.message : ''
    check(caught !== undefined && /HTTPS/.test(message), 'non-loopback HTTP refused', 'HTTPS error')
    check(!message.includes(password), 'non-loopback HTTP error hides password', true)
}

async function bootstrapSampleSpace(origin, setupCode, password, modelBaseUrl) {
    const request = createApiTransport({ mode: 'device', store: memoryStore() })
    const person = await request('createFirstAccount', {
        server: origin,
        email: sampleEmail,
        displayName: sampleName,
        password,
        setupCode,
    })
    check(person.account === sampleEmail, 'setup account', sampleEmail)
    const space = person.spaces[0]?.id
    check(Boolean(space), 'setup space', 'space id')
    const scope = { account: person.account, space }

    const created = await request('createModelConnection', {
        ...scope,
        kind: 'openai_compatible',
        name: 'Sample 1840 model',
        baseUrl: modelBaseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    check(Boolean(created?.id), 'model connection id', 'connection id')

    const tested = await request('testModelConnection', { ...scope, connection: created.id })
    check(tested?.succeeded === true, 'model test succeeded', true, tested?.succeeded)

    const refreshed = await request('fetchCatalog', { ...scope, connection: created.id })
    check(refreshed?.succeeded === true, 'model refresh succeeded', true, refreshed?.succeeded)

    await request('logout', scope)
    return created.id
}

async function startPostgres(port, password) {
    // Named before it starts, so a container that Docker made and could not start is removed too.
    owned.container = `drover-1840-pg-${randomBytes(6).toString('hex')}`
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
        detached: true,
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
    throw new Error('The server log did not print a setup code.')
}

function cleanup() {
    cleaning ??= removeOwned()
    return cleaning
}

async function removeOwned() {
    await Promise.all(
        owned.processes.map(async (child) => {
            if (stopped(child)) return
            killGroup(child, 'SIGTERM')
            await waitExit(child, 10_000)
            if (stopped(child)) return
            killGroup(child, 'SIGKILL')
            await waitExit(child, 5_000)
        }),
    )
    const model = owned.model
    owned.model = null
    if (model) await model.close().catch(() => {})
    const container = owned.container
    owned.container = null
    if (container) {
        // Docker may still be making it when a signal arrives.
        await owned.starting?.catch(() => {})
        await run('docker', ['rm', '-f', '-v', container], { allowFail: true })
    }
    const work = owned.work
    owned.work = null
    if (work) await fs.rm(work, { recursive: true, force: true }).catch(() => {})
}

function killGroup(child, signal) {
    try {
        process.kill(-child.pid, signal)
    } catch {
        try {
            child.kill(signal)
        } catch {
            // The process already exited.
        }
    }
}

function assertLoopbackOrigin(origin) {
    const url = new URL(origin)
    check(url.protocol === 'http:', 'server protocol', 'http:')
    check(url.hostname === '127.0.0.1', 'server host', '127.0.0.1')
    check(url.port !== String(reservedPort), 'server port', 'a free loopback port')
}

function check(ok, step, expected, observed) {
    if (ok) return
    const actual = typeof observed === 'number' || typeof observed === 'boolean' ? `, observed ${observed}` : ''
    throw new Error(`${step}: expected ${JSON.stringify(expected)}${actual}`)
}

function secret() {
    return randomBytes(18).toString('base64url')
}

async function freePort(exclude = new Set()) {
    for (;;) {
        const port = await bindFreePort()
        if (port !== reservedPort && !exclude.has(port)) return port
    }
}

function bindFreePort() {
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
