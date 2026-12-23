// A loopback sample server for the Windows app's checks. It holds made-up data and one account.
// Usage: node sample.mjs PORT. It prints one line for each request and event that matters.
import http from 'node:http'
import { randomBytes, randomUUID } from 'node:crypto'

const password = 'sample-password'
const createdAt = '2026-12-18T12:00:00Z'
const space = { id: randomUUID(), name: 'Sample team', slug: 'sample', role: 'owner', kind: 'team' }
const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
const bots = ['Planner', 'Scout', 'Archivist'].map((name) => ({
    id: randomUUID(), name: `Sample ${name}`, handle: name.toLowerCase(), status: 'active', model: 'sample-planner',
}))
const threads = bots.map((bot) => ({ id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: createdAt }))
const root = `/api/spaces/${space.id}`
const chat = `${root}/threads/${threads[0].id}`
const token = randomBytes(24).toString('base64url')
const connectorToken = randomBytes(24).toString('base64url')
const refreshToken = randomBytes(24).toString('base64url')

const row = (role, text, runId = randomUUID(), id = randomUUID()) => ({
    id, threadId: threads[0].id, role, createdAt, position: messages.length + 1, runId,
    authorUserId: user.userId, runPrincipalUserId: user.userId, parts: [{ kind: 'text', text }],
})
const messages = []
messages.push(row('user', 'Can you check the trail reports for the weekend?'))
messages.push(row('assistant', 'The **northern trail is closed** through Sunday after the recent storm.\n\n- The southern loop is open\n- The ranger log confirms it\n\n`trail status --all`'))

const skill = { id: randomUUID(), name: 'trail-check', description: 'Read the latest trail reports' }

let computer
let code = ''
const runs = new Map()
const signals = new Set()

async function read(request) {
    let text = ''
    for await (const part of request) text += part
    return text ? JSON.parse(text) : {}
}

function events(response) {
    response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache, no-store' })
    response.write(': sample\n\n')
    return (value) => response.write(`id: ${value.seq}\ndata: ${JSON.stringify(value)}\n\n`)
}

const pause = (ms) => new Promise((done) => setTimeout(done, ms))

async function answer(runId, response) {
    const send = events(response)
    const messageId = randomUUID()
    let seq = 0
    const event = (type, data) => send({ seq: ++seq, runId, type, data: JSON.stringify(data), createdAt })
    event('run.started', { status: 'running', attempt: 0 })
    event('step.started', { step: 1, messageId })
    const words = 'The sample reply arrives in small parts over one open connection.'
    for (const text of words.split(/(?<= )/)) {
        event('message.delta', { kind: 'text', text, messageId, partIndex: 0 })
        await pause(40)
    }
    const message = row('assistant', words, runId, messageId)
    if (!messages.some((item) => item.runId === runId && item.role === 'assistant')) messages.push(message)
    event('message.completed', { message })
    event('run.completed', { status: 'completed', attempt: 0 })
    runs.set(runId, 'completed')
    response.end()
    console.log('reply streamed')
}

async function connector(request, response, path, reply) {
    const tokens = { accessToken: connectorToken, refreshToken, expiresIn: 1200 }
    if (path === '/pair') {
        const body = await read(request)
        if (!code || body.code !== code) return reply({ title: 'Wrong code' }, 401)
        code = ''
        computer = {
            id: computer.id, name: body.name, platform: body.platform, version: body.version, folders: [], agents: [],
            allowRoutines: false, allowShared: false, connected: false, lastSeenAt: null, pairedAt: new Date().toISOString(),
            screen: null, onlyChosenBots: false, chosenBots: [],
        }
        console.log(`paired ${body.platform} ${body.version}`)
        return reply({ ...tokens, connectorId: computer.id, connectorName: body.name, accountName: user.displayName, spaceName: space.name })
    }
    if (path === '/refresh') return reply(tokens)
    if (request.headers.authorization !== `Bearer ${connectorToken}` || !computer?.pairedAt) return reply({}, 401)
    if (path === '/state') {
        const { folders, screen, version } = await read(request)
        Object.assign(computer, { folders, screen, version, connected: true, lastSeenAt: new Date().toISOString() })
        console.log(`shared screen ${screen ? `${screen.width}x${screen.height}` : 'none'} folders ${folders.length}`)
        return reply(undefined, 204)
    }
    if (request.method === 'DELETE') {
        computer = undefined
        console.log('unpaired')
        return reply(undefined, 204)
    }
    // A claim waits for work that never comes, and says when the computer goes away.
    request.on('close', () => {
        if (computer && !response.writableEnded) computer.connected = false
    })
    await pause(20_000)
    return reply(undefined, 204)
}

const server = http.createServer(async (request, response) => {
    const { pathname } = new URL(request.url, 'http://127.0.0.1')
    const reply = (value, status = 200) => {
        if (value === undefined) {
            response.writeHead(status)
            return response.end()
        }
        response.writeHead(status, { 'Content-Type': 'application/json' })
        return response.end(JSON.stringify(value))
    }
    if (pathname.startsWith('/api/connector')) return connector(request, response, pathname.slice('/api/connector'.length), reply)
    if (pathname === '/api/setup' || pathname === '/api/register') return reply({}, 404)
    if (pathname === '/api/antiforgery') {
        response.setHeader('Set-Cookie', `XSRF-TOKEN=${randomUUID()}; Path=/; SameSite=Strict`)
        return reply(undefined, 204)
    }
    if (pathname === '/api/sign-in') {
        const body = await read(request)
        if (body.email !== user.email || body.password !== password) return reply({ title: 'Wrong email or password' }, 401)
        response.setHeader('Set-Cookie', 'Drover.Session=sample; Path=/; HttpOnly')
        console.log('signed in')
        return reply(user)
    }
    if (pathname === '/api/native/session' || pathname === '/api/native/refresh') {
        console.log(pathname.slice('/api/native/'.length))
        return reply({ accessToken: token, refreshToken: randomUUID(), expiresIn: 1200 })
    }
    if (request.headers.authorization !== `Bearer ${token}`) return reply({}, 401)
    if (pathname === '/api/session') return reply(user)
    if (pathname === '/api/sign-out') {
        console.log('signed out')
        return reply(undefined, 204)
    }
    if (pathname.endsWith('/appearance')) return reply({ themeId: 'front-office', mode: process.env.SAMPLE_MODE ?? 'light', accent: 'theme', liveness: 'trail-ticker' })
    if (pathname === `${root}/connectors`) return reply(computer?.pairedAt ? [computer] : [])
    if (pathname === `${root}/connectors/pairing`) {
        computer = { id: randomUUID() }
        code = 'ABCD-EFGH-JKLM'
        return reply({ connectorId: computer.id, code, expiresAt: new Date(Date.now() + 600_000).toISOString() })
    }
    if (pathname === `${root}/bots`) return reply(bots)
    if (pathname.endsWith('/skills')) return reply({ skills: [skill], maxSkills: null })
    if (pathname === `${root}/threads`) return reply(threads)
    if (pathname.endsWith('/messages/page')) return reply({ messages: pathname.startsWith(chat) ? messages : [], hasEarlier: false })
    if (pathname === `${chat}/messages` && request.method === 'POST') {
        const { text, references } = await read(request)
        const runId = randomUUID()
        runs.set(runId, 'running')
        const message = row('user', text, runId)
        messages.push(message)
        console.log(`message ${JSON.stringify(text)}`)
        if (references?.some((item) => item.id === skill.id)) console.log('message names a skill')
        return reply({ message, run: { id: runId, threadId: threads[0].id } })
    }
    if (pathname.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
    if (pathname.endsWith('/voice/options')) return reply({ listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} })
    if (pathname.endsWith('/stream')) {
        events(response)
        signals.add(response)
        return
    }
    const run = pathname.match(/\/runs\/([^/]+)(\/events)?$/)
    if (run) return run[2] ? answer(run[1], response) : reply({ id: run[1], status: runs.get(run[1]) ?? 'completed', lastEventSeq: 0 })
    for (const thread of threads) {
        if (pathname.endsWith(thread.id) || pathname.endsWith(`${thread.botId}/main-thread`)) return reply(thread)
    }
    return reply([])
})
server.listen(Number(process.argv[2]), '127.0.0.1', () => console.log('ready'))
