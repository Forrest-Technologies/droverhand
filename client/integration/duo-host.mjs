// Disposable Duo live simulator stack for #1854. Starts PostgreSQL, a sample model,
// and this worktree's Drover.Server, seeds a labeled sample space, then waits
// until SIGINT/SIGTERM. Cleans up only resources this process started.
import { spawn } from 'node:child_process'
import { randomBytes, randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { sampleAltModelId, sampleModelId, startDuoSampleModel } from './duo-model.mjs'

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const serverProject = path.join(repository, 'src/Drover.Server/Drover.Server.csproj')
const serverDll = path.join(repository, 'src/Drover.Server/bin/Debug/net11.0/Drover.Server.dll')
const sampleEmail = 'sample.1854.duo@example.test'
const sampleName = 'Sample 1854 duo'
const sampleBot = 'Sample bot 1854 duo'
const postgresImage = 'postgres:17-alpine'
const reservedPort = 8080

const owned = {
    work: null,
    container: null,
    server: null,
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
    console.error(error instanceof Error ? error.stack ?? error.message : error)
    process.exitCode = 1
    await cleanup()
}

async function main() {
    await fs.access(serverDll)
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1854-duo-'))
    await fs.chmod(owned.work, 0o700)
    const keys = path.join(owned.work, 'keys')
    const files = path.join(owned.work, 'files')
    await fs.mkdir(keys)
    await fs.mkdir(files)

    const pgPort = await freePort()
    const serverPort = await freePort()
    const pgPassword = secret()
    const ownerPassword = secret()
    const appPassword = secret()
    const samplePassword = `Sample-1854-duo-${secret()}`

    await startPostgres(pgPort, pgPassword)
    owned.model = await startDuoSampleModel()
    const origin = `http://127.0.0.1:${serverPort}`
    assertLoopbackOrigin(origin)
    const serverLog = path.join(owned.work, 'server.log')
    owned.server = startServer({
        origin,
        pgPort,
        pgPassword,
        ownerPassword,
        appPassword,
        keys,
        files,
        logFile: serverLog,
    })
    watchServer()
    await waitForReady(origin, owned.server)
    const setupCode = await waitForSetupCode(serverLog)
    const seeded = await seedSampleSpace(origin, setupCode, samplePassword, owned.model.baseUrl)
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
                botId: seeded.botId,
                space: seeded.space,
                connection: seeded.connection,
                model: sampleModelId,
                altModel: sampleAltModelId,
                work: owned.work,
                container: owned.container,
                serverPid: owned.server.pid,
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

async function seedSampleSpace(origin, setupCode, password, modelBaseUrl) {
    const jar = new Map()
    const antiforgery = await issueAntiforgery(origin, jar)
    const setup = await call(origin, 'POST', '/api/setup', {
        jar,
        antiforgery,
        body: { email: sampleEmail, displayName: sampleName, password, setupCode },
    })
    check(setup.status === 201, 'setup status', 201, setup.status)
    const signedAntiforgery = jar.get('XSRF-TOKEN')
    check(Boolean(signedAntiforgery) && signedAntiforgery !== antiforgery, 'setup refreshed antiforgery', 'a new XSRF-TOKEN')
    const session = await call(origin, 'POST', '/api/native/session', { jar, antiforgery: signedAntiforgery })
    check(session.status === 200, 'native session status', 200, session.status)
    const bearer = session.value.accessToken
    const spaces = setup.value.spaces
    check(Array.isArray(spaces) && spaces[0]?.id, 'setup space', 'space id')
    const space = spaces[0].id

    const created = await call(origin, 'POST', `/api/spaces/${space}/model-connections`, {
        bearer,
        body: {
            kind: 'openai_compatible',
            name: 'Sample 1854 duo model',
            baseUrl: modelBaseUrl,
            apiKey: null,
            defaultModel: sampleModelId,
        },
    })
    check(created.status === 201, 'model connection status', 201, created.status)
    const connection = created.value.id

    const tested = await call(origin, 'POST', `/api/spaces/${space}/model-connections/${connection}/test`, { bearer })
    check(tested.status === 200, 'model test status', 200, tested.status)
    check(tested.value?.succeeded === true, 'model test succeeded', true)

    const refreshed = await call(origin, 'POST', `/api/spaces/${space}/model-connections/${connection}/models/refresh`, {
        bearer,
    })
    check(refreshed.status === 200, 'model refresh status', 200, refreshed.status)

    const bot = await call(origin, 'POST', `/api/spaces/${space}/bots`, {
        bearer,
        body: {
            name: sampleBot,
            instructions: 'Reply with the sample text only.',
            modelConnectionId: connection,
            model: sampleModelId,
            parentBotId: null,
            requestId: randomUUID(),
        },
    })
    check(bot.status === 201, 'create bot status', 201, bot.status)
    check(typeof bot.value?.id === 'string', 'create bot id', 'bot id')
    return { space, connection, botId: bot.value.id }
}

async function issueAntiforgery(origin, jar) {
    const response = await fetch(`${origin}/api/antiforgery`, { redirect: 'manual' })
    storeCookies(jar, response)
    const token = jar.get('XSRF-TOKEN')
    check(Boolean(token), 'antiforgery cookie', 'XSRF-TOKEN')
    return token
}

async function call(origin, method, pathName, { jar, antiforgery, bearer, body } = {}) {
    const headers = { accept: 'application/json' }
    if (body !== undefined) headers['content-type'] = 'application/json'
    if (jar && jar.size > 0) headers.cookie = [...jar].map(([name, value]) => `${name}=${value}`).join('; ')
    if (antiforgery && method !== 'GET') headers['x-xsrf-token'] = antiforgery
    if (bearer) headers.authorization = `Bearer ${bearer}`
    const response = await fetch(`${origin}${pathName}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        redirect: 'manual',
    })
    if (jar) storeCookies(jar, response)
    const text = await response.text()
    let value
    if (text) {
        try {
            value = JSON.parse(text)
        } catch {
            value = text
        }
    }
    return { status: response.status, value }
}

function storeCookies(jar, response) {
    const cookies = typeof response.headers.getSetCookie === 'function' ? response.headers.getSetCookie() : []
    for (const cookie of cookies) {
        const pair = cookie.split(';')[0]
        const eq = pair.indexOf('=')
        if (eq <= 0) continue
        jar.set(pair.slice(0, eq).trim(), pair.slice(eq + 1).trim())
    }
}

async function startPostgres(port, password) {
    const container = await run('docker', [
        'run',
        '-d',
        '--name',
        `drover-1854-duo-pg-${process.pid}`,
        '--tmpfs',
        '/var/lib/postgresql/data:rw,size=256m',
        '-e',
        `POSTGRES_PASSWORD=${password}`,
        '-p',
        `127.0.0.1:${port}:5432`,
        postgresImage,
    ])
    owned.container = container.stdout.trim()
    check(Boolean(owned.container), 'postgres container id', 'container id')
    const deadline = Date.now() + 60_000
    while (Date.now() < deadline) {
        const ready = await run('docker', ['exec', owned.container, 'pg_isready', '-U', 'postgres'], { allowFail: true })
        if (ready.code === 0) return
        await sleep(500)
    }
    throw new Error('The disposable PostgreSQL container did not become ready.')
}

function startServer({ origin, pgPort, pgPassword, ownerPassword, appPassword, keys, files, logFile }) {
    const child = spawn(
        'dotnet',
        ['run', '--project', serverProject, '--no-build', '--no-launch-profile'],
        {
            cwd: repository,
            detached: true,
            env: {
                ...process.env,
                ASPNETCORE_ENVIRONMENT: 'Development',
                ASPNETCORE_URLS: origin,
                Database__Host: '127.0.0.1',
                Database__Port: String(pgPort),
                Database__Database: 'postgres',
                Database__Password: pgPassword,
                Database__OwnerPassword: ownerPassword,
                Database__AppPassword: appPassword,
                Database__TimeoutSeconds: '15',
                DataProtection__KeyPath: keys,
                Files__Path: files,
            },
            stdio: ['ignore', 'pipe', 'pipe'],
        },
    )
    const write = (chunk) => {
        const text = chunk.toString()
        fs.appendFile(logFile, text).catch(() => {})
    }
    child.stdout.on('data', write)
    child.stderr.on('data', write)
    return child
}

function watchServer() {
    const child = owned.server
    if (!child) return
    child.once('exit', (code, signal) => {
        if (stopping || owned.server !== child) return
        console.error(`SERVER_EXIT code=${code} signal=${signal}`)
        void stop('SERVER_EXIT', 1)
    })
}

async function waitForReady(origin, child) {
    const deadline = Date.now() + 180_000
    while (Date.now() < deadline) {
        if (child.exitCode !== null) {
            throw new Error('Drover.Server exited before it was ready.')
        }
        try {
            const response = await fetch(`${origin}/health/ready`)
            if (response.ok) return
        } catch {
            // The server is still starting.
        }
        await sleep(500)
    }
    throw new Error('Drover.Server did not become ready.')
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

async function cleanup() {
    if (cleaning) return cleaning
    cleaning = (async () => {
        const server = owned.server
        owned.server = null
        if (server && server.exitCode === null) {
            killGroup(server, 'SIGTERM')
            await waitExit(server, 10_000)
            if (server.exitCode === null) killGroup(server, 'SIGKILL')
            await waitExit(server, 2_000)
        }
        const model = owned.model
        owned.model = null
        if (model) await model.close().catch(() => {})
        const container = owned.container
        owned.container = null
        if (container) {
            await run('docker', ['rm', '-f', container], { allowFail: true })
        }
        const work = owned.work
        owned.work = null
        if (work) await fs.rm(work, { recursive: true, force: true }).catch(() => {})
    })()
    return cleaning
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

async function freePort() {
    for (;;) {
        const port = await bindFreePort()
        if (port !== reservedPort) return port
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

function run(command, args, { allowFail = false } = {}) {
    return new Promise((resolve, reject) => {
        const child = spawn(command, args, { stdio: ['ignore', 'pipe', 'pipe'] })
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

function waitExit(child, ms) {
    if (child.exitCode !== null) return Promise.resolve()
    return new Promise((resolve) => {
        const timer = setTimeout(resolve, ms)
        child.once('exit', () => {
            clearTimeout(timer)
            resolve()
        })
    })
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms))
}
