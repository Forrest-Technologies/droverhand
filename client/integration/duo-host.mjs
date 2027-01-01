// Disposable Duo live simulator stack for #1854. Starts PostgreSQL, a sample model,
// and this worktree's Python server and single worker, seeds a labeled sample space,
// then waits until SIGINT/SIGTERM. Cleans up only resources this process started.
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createApiTransport } from '../src/actions.ts'
import { memoryStore } from '../src/session.ts'
import { sampleAltModelId, sampleModelId, startDuoSampleModel } from './duo-model.mjs'
import { databaseSettings, postgresImage, python, servingSettings, writeKeys } from './python-server.mjs'

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const gallery = process.argv.includes('--exchanges') ? await import('./bot-exchanges.mjs')
    : process.argv.includes('--readme') ? await import('../../docs/images/readme/scenes.mjs') : null
// Keeps the seeded README space running, so a phone or a desktop app can sign in and be captured.
const hold = process.argv.includes('--hold')
const sampleEmail = process.argv.includes('--readme') ? 'sample@example.test' : 'sample.1854.duo@example.test'
const sampleName = gallery ? 'Sample astronomy club' : 'Sample 1854 duo'
const sampleBot = gallery?.lead ?? 'Sample bot 1854 duo'
const reservedPort = 8080

const owned = {
    work: null,
    container: null,
    starting: null,
    processes: [],
    server: null,
    worker: null,
    model: null,
}

let stopping = false
let cleaning = null

process.on('SIGINT', () => {
    void stop('SIGINT', 0)
})
process.on('SIGTERM', () => {
    void stop('SIGTERM', 0)
})

try {
    await main()
} catch (error) {
    stopping = true
    console.error(error instanceof Error ? error.stack ?? error.message : error)
    process.exitCode = 1
    await cleanup()
}

async function main() {
    await fs.access(python(repository)).catch(() => {
        throw new Error('No Python environment. Run uv sync --locked in backend/, or set DROVER_SMOKE_PYTHON.')
    })
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1854-duo-'))
    await fs.chmod(owned.work, 0o700)
    const keys = path.join(owned.work, 'keys')
    const files = path.join(owned.work, 'files')
    await fs.mkdir(files, { mode: 0o700 })
    await writeKeys(keys)

    const pgPort = await freePort()
    const serverPort = await freePort(new Set([pgPort]))
    const passwords = { superuser: secret(), owner: secret(), app: secret() }
    const samplePassword = `Sample-1854-duo-${secret()}`

    await startPostgres(pgPort, passwords.superuser)
    owned.model = await startDuoSampleModel(gallery?.reply)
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
    const serving = servingSettings({
        pgPort, appPassword: passwords.app, serverPort, keys, files,
        webRoot: gallery ? path.join(repository, 'client/dist/browser') : undefined,
    })
    owned.server = startProcess([], serving, serverLog)
    watchProcess(owned.server, 'SERVER_EXIT')
    await waitForReady(origin, owned.server)
    owned.worker = startProcess(['--worker'], serving, workerLog)
    watchProcess(owned.worker, 'WORKER_EXIT')
    if (process.argv.includes('--exchanges')) {
        const second = startProcess(['--worker'], serving, path.join(owned.work, 'second-worker.log'))
        watchProcess(second, 'SECOND_WORKER_EXIT')
    }

    const setupCode = await waitForSetupCode(serverLog)
    await bootstrapSampleSpace(origin, setupCode, samplePassword, owned.model.baseUrl)
    check(!stopped(owned.server) && !stopped(owned.worker), 'Python API and worker stayed running', true)

    if (gallery && !hold) return cleanup()

    const statePath = path.join(owned.work, 'state.json')
    await fs.writeFile(
        statePath,
        JSON.stringify(
            {
                origin,
                email: sampleEmail,
                password: samplePassword,
                displayName: sampleName,
                bot: sampleBot,
                model: sampleModelId,
                altModel: sampleAltModelId,
                work: owned.work,
                container: owned.container,
                serverPid: owned.server.pid,
                workerPid: owned.worker.pid,
            },
            null,
            2,
        ),
        { mode: 0o600 },
    )
    console.log(`READY origin=${origin}`)
    console.log(`STATE ${statePath}`)
    console.log(`EMAIL ${sampleEmail}`)
    console.log(`NAME ${sampleName}`)
    console.log(`BOT ${sampleBot}`)
    await new Promise(() => {})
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
        name: gallery ? 'Sample model' : 'Sample 1854 duo model',
        baseUrl: modelBaseUrl,
        apiKey: null,
        defaultModel: sampleModelId,
    })
    check(Boolean(created?.id), 'model connection id', 'connection id')

    const tested = await request('testModelConnection', { ...scope, connection: created.id })
    check(tested?.succeeded === true, 'model test succeeded', true, tested?.succeeded)

    const refreshed = await request('fetchCatalog', { ...scope, connection: created.id })
    check(refreshed?.succeeded === true, 'model refresh succeeded', true, refreshed?.succeeded)

    const bot = await request('makeBot', {
        ...scope,
        key: await request('newBot', scope),
        name: sampleBot,
        instructions: gallery?.instructions ?? 'Reply with the sample text only.',
        connection: created.id,
        model: sampleModelId,
    })
    check(typeof bot?.summary?.id === 'string', 'create bot id', 'bot id')
    if (gallery) {
        await gallery.capture({
            origin, email: sampleEmail, password, request, scope,
            bot: bot.summary.id, connection: created.id, model: sampleModelId, hold, sql,
        })
    }
    await request('logout', scope)
}

async function startPostgres(port, password) {
    // Named before it starts, so a container that Docker made and could not start is removed too.
    owned.container = `drover-1854-duo-pg-${randomBytes(6).toString('hex')}`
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

// Writes what a sample cannot earn, such as a tested phone provider, without calling that provider.
async function sql(statement) {
    await run('docker', ['exec', owned.container, 'psql', '-U', 'postgres', '-v', 'ON_ERROR_STOP=1', '-c', statement])
}

function startProcess(args, env, logFile) {
    if (cleaning || stopping) throw new Error('The Duo stack is stopping.')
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

function watchProcess(child, label) {
    if (!child) return
    child.once('exit', (code, signal) => {
        if (stopping || cleaning) return
        console.error(`${label} code=${code} signal=${signal}`)
        void stop(label, 1)
    })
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

async function stop(signal, code) {
    if (stopping) return
    stopping = true
    console.log(`STOP ${signal}`)
    await cleanup()
    process.exit(code)
}

function cleanup() {
    cleaning ??= removeOwned()
    return cleaning
}

async function removeOwned() {
    owned.server = null
    owned.worker = null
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
