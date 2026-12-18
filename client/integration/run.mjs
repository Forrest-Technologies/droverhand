// Disposable shared-client smoke for #1854. Starts its own PostgreSQL, sample model,
// and Drover.Server, then exercises createApiTransport. Cleans up only those resources.
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createApiTransport } from '../src/actions.ts'
import { memoryStore } from '../src/session.ts'
import { sampleModelId, sampleReply, startSampleModel } from './model.mjs'

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const sampleEmail = 'sample.1854@example.test'
const sampleName = 'Sample 1854'
const sampleBot = 'Sample bot 1854'
const sampleHello = 'Sample 1854 hello'
const postgresImage = 'postgres:17-alpine'

const owned = {
    work: null,
    container: null,
    server: null,
    model: null,
}

const evidence = []

try {
    await main()
    console.log('Shared client smoke passed.')
    for (const line of evidence) console.log(`- ${line}`)
} catch (error) {
    console.error(error instanceof Error ? error.stack ?? error.message : error)
    process.exitCode = 1
} finally {
    await cleanup()
}

async function main() {
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1854-'))
    const keys = path.join(owned.work, 'keys')
    const files = path.join(owned.work, 'files')
    await fs.mkdir(keys)
    await fs.mkdir(files)

    const pgPort = await freePort()
    const serverPort = await freePort()
    const pgPassword = secret()
    const ownerPassword = secret()
    const appPassword = secret()
    const samplePassword = `Sample-1854-${secret()}`

    await startPostgres(pgPort, pgPassword)
    owned.model = await startSampleModel()
    const origin = `http://127.0.0.1:${serverPort}`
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
    await waitForReady(origin, owned.server)
    const setupCode = await waitForSetupCode(serverLog)
    const connection = await seedSampleSpace(origin, setupCode, samplePassword, owned.model.baseUrl)

    const store = memoryStore()
    const request = createApiTransport({ mode: 'device', store })
    const person = await request('login', { address: origin, email: sampleEmail, password: samplePassword })
    check(person.account === sampleEmail, 'login account', sampleEmail, person.account)
    check(person.displayName === sampleName, 'login display name', sampleName, person.displayName)
    check(person.sessionOnly === false, 'login stored a device session', false, person.sessionOnly)
    check(Array.isArray(person.spaces) && person.spaces.length === 1, 'login space count', 1, person.spaces?.length)
    const space = person.spaces[0].id
    const scope = { account: person.account, space }
    evidence.push(`signed in as ${person.displayName} <${person.account}>`)

    const restored = createApiTransport({ mode: 'device', store })
    const address = await restored('address')
    check(address === origin, 'restored origin', origin, address)
    const again = await restored('resume', { address })
    check(again?.account === sampleEmail, 'session restore account', sampleEmail, again?.account)
    evidence.push('session restore returned the sample account')

    await exerciseEditor(request, scope, connection)
    const bots = await request('bots', scope)
    const bot = bots.find((item) => item.name === sampleBot)
    check(Boolean(bot), 'sample bot listed', sampleBot, bots.map((item) => item.name).join(', ') || '(none)')
    evidence.push(`listed sample bot ${bot.id}`)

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

    const live = []
    const watched = await withTimeout(
        request('watch', { ...scope, run: sent.run, subscription: 1 }, (activity) => {
            live.push(activity)
        }),
        60_000,
        'run stream',
    )
    check(watched.status === 'completed', 'run status', 'completed', watched.status)
    const liveText = live.map((item) => item.text).find((text) => text.includes(sampleReply)) ?? live.at(-1)?.text
    check(liveText === sampleReply, 'streamed reply', sampleReply, liveText)
    evidence.push(`run stream completed with ${sampleReply}`)

    const replayed = []
    const replay = await withTimeout(
        request('watch', { ...scope, run: sent.run, subscription: 2 }, (activity) => {
            replayed.push(activity)
        }),
        60_000,
        'run replay',
    )
    check(replay.status === 'completed', 'replay status', 'completed', replay.status)
    const replayText = replayed.map((item) => item.text).find((text) => text.includes(sampleReply)) ?? replayed.at(-1)?.text
    check(replayText === sampleReply, 'replayed reply', sampleReply, replayText)
    evidence.push('replayed the completed run from sequence 0')

    const history = await request('history', { ...scope, thread: opened.id })
    const texts = history.messages.map((message) => message.text)
    check(texts.includes(sampleHello), 'history has sample hello', sampleHello, texts.join(' | '))
    check(texts.includes(sampleReply), 'history has sample reply', sampleReply, texts.join(' | '))
    evidence.push(`history after send: ${texts.join(' | ')}`)

    await request('seen', { ...scope, thread: opened.id })
    const seenInbox = await request('inbox', scope)
    const seenThread = seenInbox.find((thread) => thread.id === opened.id)
    check(seenThread?.attention?.hasNew !== true, 'seen cleared hasNew', false, seenThread?.attention?.hasNew)
    evidence.push('marked the main thread seen')

    const restoredAfter = await restored('resume', { address: origin })
    check(restoredAfter?.account === sampleEmail, 'restore still signed in before logout', sampleEmail, restoredAfter?.account)

    await request('logout', scope)
    const afterLogout = await restored('resume', { address: origin })
    check(afterLogout == null, 'restore after sign-out', null, afterLogout)
    let inboxAfter = 'inbox still ran'
    try {
        await request('inbox', scope)
    } catch (error) {
        inboxAfter = error instanceof Error ? error.message : String(error)
    }
    check(inboxAfter !== 'inbox still ran', 'inbox after sign-out refused', 'an error', inboxAfter)
    evidence.push('sign-out cleared the session')
}

async function seedSampleSpace(origin, setupCode, password, modelBaseUrl) {
    const jar = new Map()
    const antiforgery = await issueAntiforgery(origin, jar)
    const setup = await call(origin, 'POST', '/api/setup', {
        jar,
        antiforgery,
        body: { email: sampleEmail, displayName: sampleName, password, setupCode },
    })
    check(setup.status === 201, 'setup status', 201, setup.status, setup.value)
    // Setup signs the sample account in and issues a fresh antiforgery token for that person.
    const signedAntiforgery = jar.get('XSRF-TOKEN')
    check(Boolean(signedAntiforgery) && signedAntiforgery !== antiforgery, 'setup refreshed antiforgery', 'a new XSRF-TOKEN', signedAntiforgery)
    const session = await call(origin, 'POST', '/api/native/session', { jar, antiforgery: signedAntiforgery })
    check(session.status === 200, 'native session status', 200, session.status, session.value)
    const bearer = session.value.accessToken
    const spaces = setup.value.spaces
    check(Array.isArray(spaces) && spaces[0]?.id, 'setup space', 'space id', spaces)
    const space = spaces[0].id

    const created = await call(origin, 'POST', `/api/spaces/${space}/model-connections`, {
        bearer,
        body: {
            kind: 'openai_compatible',
            name: 'Sample 1854 model',
            baseUrl: modelBaseUrl,
            apiKey: null,
            defaultModel: sampleModelId,
        },
    })
    check(created.status === 201, 'model connection status', 201, created.status, created.value)
    const connectionId = created.value.id

    const tested = await call(origin, 'POST', `/api/spaces/${space}/model-connections/${connectionId}/test`, { bearer })
    check(tested.status === 200, 'model test status', 200, tested.status, tested.value)
    check(tested.value?.succeeded === true, 'model test succeeded', true, tested.value)

    const refreshed = await call(origin, 'POST', `/api/spaces/${space}/model-connections/${connectionId}/models/refresh`, {
        bearer,
    })
    check(refreshed.status === 200, 'model refresh status', 200, refreshed.status, refreshed.value)

    return connectionId
}

async function exerciseEditor(request, scope, connection) {
    const connections = await request('connections', scope)
    check(connections.some(item => item.id === connection), 'listed sample connection', true)
    const catalog = await request('catalog', { ...scope, connection })
    check(catalog.some(item => item.model === sampleModelId), 'listed sample model', true)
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

async function issueAntiforgery(origin, jar) {
    const response = await fetch(`${origin}/api/antiforgery`, { redirect: 'manual' })
    storeCookies(jar, response)
    const token = jar.get('XSRF-TOKEN')
    check(Boolean(token), 'antiforgery cookie', 'XSRF-TOKEN', [...jar.keys()].join(', '))
    return token
}

async function call(origin, method, path, { jar, antiforgery, bearer, body } = {}) {
    const headers = { accept: 'application/json' }
    if (body !== undefined) headers['content-type'] = 'application/json'
    if (jar && jar.size > 0) headers.cookie = [...jar].map(([name, value]) => `${name}=${value}`).join('; ')
    if (antiforgery && method !== 'GET') headers['x-xsrf-token'] = antiforgery
    if (bearer) headers.authorization = `Bearer ${bearer}`
    const response = await fetch(`${origin}${path}`, {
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
        `drover-1854-pg-${process.pid}`,
        '--tmpfs',
        '/var/lib/postgresql/data:rw,size=256m',
        '-e',
        `POSTGRES_PASSWORD=${password}`,
        '-p',
        `127.0.0.1:${port}:5432`,
        postgresImage,
    ])
    owned.container = container.stdout.trim()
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
        ['run', '--project', path.join(repository, 'src/Drover.Server/Drover.Server.csproj'), '--no-build', '--no-launch-profile'],
        {
            cwd: repository,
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

async function waitForReady(origin, child) {
    const deadline = Date.now() + 180_000
    while (Date.now() < deadline) {
        if (child.exitCode !== null) {
            throw new Error(`Drover.Server exited before it was ready.`)
        }
        try {
            const response = await fetch(`${origin}/health/ready`)
            if (response.ok) return
        } catch {
            // The server is still starting.
        }
        await sleep(500)
    }
    throw new Error(`Drover.Server did not become ready.`)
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

async function cleanup() {
    if (owned.server && owned.server.exitCode === null) {
        owned.server.kill('SIGTERM')
        await waitExit(owned.server, 10_000)
        if (owned.server.exitCode === null) owned.server.kill('SIGKILL')
    }
    if (owned.model) await owned.model.close().catch(() => {})
    if (owned.container) {
        await run('docker', ['rm', '-f', owned.container], { allowFail: true })
    }
    if (owned.work) await fs.rm(owned.work, { recursive: true, force: true }).catch(() => {})
}

function check(ok, step, expected, observed) {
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

function withTimeout(promise, ms, step) {
    let timer
    const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(`${step} did not finish within ${ms} ms`)), ms)
    })
    return Promise.race([promise, timeout]).finally(() => clearTimeout(timer))
}
