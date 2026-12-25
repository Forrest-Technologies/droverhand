// A loopback sample server for the Windows app's checks. It holds made-up data and one account.
// Usage: node sample.mjs PORT. It prints one line for each request and event that matters.
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createHash, randomBytes, randomUUID } from 'node:crypto'
import { deflateSync, crc32 } from 'node:zlib'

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

// What bots wrote down. The last page came from outside, so its row says that nobody checked it.
const pages = [
    ['index', 'Sample guide', 'Start with [Northern trail](trails/north.md).'],
    ['trails/north', 'Northern trail', 'Closed after the storm. Take the [Southern loop](south.md).'],
    ['trails/south', 'Southern loop', 'Open all year.'],
    ['trails/bridge', 'Old bridge', 'A visitor says that it is closed.'],
].map(([path, title, text]) => ({ id: randomUUID(), path, title, text, tainted: path === 'trails/bridge', updatedAt: createdAt }))
const pageLinks = [[0, 1], [1, 2]].map(([from, to]) => ({ from: pages[from].id, to: pages[to].id, path: pages[to].path }))
const knowledge = randomUUID()
const listed = ({ id, path, title, tainted, updatedAt }) => ({ id, path, title, tainted, updatedAt })
const pageOf = (page) => ({
    ...page, baseId: knowledge, source: null, createdAt,
    links: pageLinks.filter((link) => link.from === page.id).map((link) => ({ path: link.path, id: link.to, title: pages.find((item) => item.id === link.to).title })),
    linkedFrom: pageLinks.filter((link) => link.to === page.id).map((link) => {
        const { id, path, title } = pages.find((item) => item.id === link.from)
        return { id, path, title }
    }),
})

// A bot waits for a person to take over the screen of its sandbox.
const waitingRun = randomUUID()
let handover = {
    id: randomUUID(), runId: waitingRun, rootRunId: waitingRun, threadId: threads[0].id, botId: bots[0].id, botName: bots[0].name,
    toolName: 'computer.handover', arguments: JSON.stringify({ reason: 'Sign in to the map.' }), kind: 'takeover', since: createdAt,
}
const skill = { id: randomUUID(), name: 'trail-check', description: 'Read the latest trail reports' }

const voice = { sources: [], selected: {
    connectionId: null, connectionName: 'Sample', model: 'sample-voice', automatic: true, isServer: true, isPrivateAddress: false,
} }
const files = new Map()
let style = ''
let jobs = []
let computer
let code = ''
const runs = new Map()
const signals = new Set()
let offlineUntil = 0
let refused = 0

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
    const long = messages.at(-1)?.parts[0].text === 'long'
    const words = long ? Array.from({ length: 90 }, (_, line) => `Line ${line + 1} of a long sample reply.\n\n`).join('')
        : 'The sample reply arrives in small parts over one open connection.'
    for (const text of words.split(long ? /(?<=\n\n)/ : /(?<= )/)) {
        event('message.delta', { kind: 'text', text, messageId, partIndex: 0 })
        await pause(long ? 100 : 40)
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
        jobs = folders.length ? [['read_file', { path: 'shared.txt' }]] : []
        if (screen && folders.length) {
            // The server names a run and a chat by their ids without dashes.
            const [run, conversation] = [randomUUID(), threads[0].id].map((id) => id.replaceAll('-', ''))
            jobs.push(['screen_open', { app: process.env.SAMPLE_APP ?? 'Notepad', run, conversation, bot: bots[0].name }])
        }
        return reply(undefined, 204)
    }
    if (request.method === 'DELETE') {
        computer = undefined
        console.log('unpaired')
        return reply(undefined, 204)
    }
    if (path === '/jobs/claim' && jobs.length) {
        const [kind, body] = jobs.shift()
        return reply({ id: kind, claimId: randomUUID(), kind, request: body, unattended: false, shared: false })
    }
    if (path.endsWith('/heartbeat')) return reply({ cancel: false })
    if (path.endsWith('/output')) return reply(undefined, 204)
    if (path.endsWith('/result')) {
        console.log(`result ${path.split('/').at(-2)} ${JSON.stringify((await read(request)).result)}`)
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
    const { pathname, searchParams } = new URL(request.url, 'http://127.0.0.1')
    const reply = (value, status = 200) => {
        if (value === undefined) {
            response.writeHead(status)
            return response.end()
        }
        response.writeHead(status, { 'Content-Type': 'application/json' })
        return response.end(JSON.stringify(value))
    }
    // A computer that has just started may not reach the server yet.
    if (pathname === '/sample/offline') {
        offlineUntil = Date.now() + Number(searchParams.get('seconds')) * 1000
        return reply({})
    }
    if (pathname === '/sample/listening') return reply({ listening: signals.size, refused })
    if (Date.now() < offlineUntil) {
        ++refused
        return request.destroy()
    }
    if (pathname.startsWith('/api/connector')) return connector(request, response, pathname.slice('/api/connector'.length), reply)
    // The check asks for a finished run in a chat, as if a routine had run.
    if (pathname === '/sample/finish') {
        const thread = threads[Number(searchParams.get('chat') ?? 0)]
        thread.attention = { waitingForYou: false, hasNew: true, failed: false }
        for (const open of signals) open.write(`data: ${JSON.stringify({ kind: 'run.finished', threadId: thread.id })}\n\n`)
        return reply({ listening: signals.size })
    }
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
    if (pathname === '/api/account/style') return reply({ text: style })
    if (pathname.endsWith('/notify')) {
        console.log(`notify read ${bots.find((bot) => pathname.includes(bot.id))?.name}`)
        return reply({ notifies: true })
    }
    if (pathname.endsWith('/sandbox')) return reply({
        available: true, hasSandbox: true, state: 'running', screenStream: true, lastUsedAt: null, desktop: true,
        botWorking: false, desktopOffered: true, pausedByPersonAt: null, terminal: true,
    })
    if (pathname.endsWith('/files/rules') || pathname.endsWith('/attachment-rules')) return reply({ maxFileBytes: 1_000_000, maxFilesPerMessage: 10, modelReadsImages: true, hasSandbox: false })
    if (pathname === `${chat}/files` && request.method === 'POST') {
        const parts = []
        for await (const part of request) parts.push(part)
        const bytes = Buffer.concat(parts)
        const file = { id: randomUUID(), name: searchParams.get('name'), contentType: 'text/plain', kind: 'text', size: bytes.length }
        files.set(file.id, bytes)
        console.log(`uploaded ${JSON.stringify(file.name)} ${JSON.stringify(bytes.toString())}`)
        return reply(file, 201)
    }
    const file = pathname.match(/\/files\/([^/]+)(\/native-preview)?$/)
    if (file && files.has(file[1])) {
        const bytes = files.get(file[1])
        if (request.method === 'DELETE') return reply(undefined, 204)
        if (file[2]) return reply({ markdown: bytes.toString() })
        response.writeHead(200, { 'Content-Type': 'text/plain', 'Content-Length': bytes.length, 'Content-Disposition': 'attachment' })
        return response.end(bytes)
    }
    if (pathname === `${root}/bots`) return reply(bots)
    if (pathname === `${root}/runs/waiting`) return reply({ calls: handover ? [handover] : [] })
    const step = pathname.match(/\/tool-calls\/([^/]+)\/(takeover|handback)$/)
    if (step && step[1] === handover?.id) {
        const { id, threadId, botId } = { ...handover, id: handover.runId }
        if (step[2] === 'handback') {
            console.log(`handed back ${(await read(request)).done}`)
            handover = undefined
        }
        return reply({ id, threadId, botId, rootRunId: id, status: 'waiting', attempt: 1 })
    }
    if (pathname === `${root}/threads/search`) {
        const { query } = await read(request)
        console.log(`searched ${JSON.stringify(query)}`)
        return reply({
            hits: messages.slice(0, 2).map((message) => ({
                messageId: message.id, threadId: message.threadId, botId: bots[0].id, botName: bots[0].name, inMainConversation: true,
                fromBot: message.role === 'assistant', sentAt: createdAt, snippet: message.parts[0].text.slice(0, 60), matches: [],
            })),
        })
    }
    if (pathname === `${root}/knowledge`) return reply({
        bases: [{ id: knowledge, name: 'Sample trails', botId: null, bots: [], pages: pages.length, unchecked: 1, updatedAt: createdAt }],
        pages: pages.length, maxPages: 1000, maxPageCharacters: 100_000,
    })
    if (pathname.startsWith(`${root}/knowledge/${knowledge}/`)) {
        const place = pathname.slice(`${root}/knowledge/${knowledge}/`.length)
        const page = pages.find((item) => place === `pages/${item.id}`)
        if (page && request.method === 'PUT') {
            const { path, title, text } = await read(request)
            Object.assign(page, { path, title, text, updatedAt: new Date().toISOString() })
            console.log(`page saved ${JSON.stringify(title)}`)
            return reply({ page: pageOf(page), changeId: null })
        }
        if (page) return reply(pageOf(page))
        if (place === 'pages') return reply(pages.map(listed))
        if (place === 'graph') return reply({ pages: pages.map(listed), links: pageLinks })
        if (place === 'changes') return reply({ changes: [], older: null })
        if (place === 'import-file/review') {
            const { files } = await read(request)
            console.log(`reviewed ${JSON.stringify(files.map((file) => `${file.path}=${file.text}`).sort().join(' '))}`)
            return reply({
                reviewed: 'sample-review', otherFiles: 0, problem: null,
                pages: files.map(({ path, text }) => ({ path: path.replace(/\.md$/, ''), title: text, text, cut: false, change: 'new', problem: null })),
            })
        }
        if (place === 'import-file') {
            if (searchParams.get('reviewed') !== 'sample-review') return reply({ detail: 'This import is not what you reviewed. Review it again.' }, 409)
            const { files } = await read(request)
            console.log(`imported ${files.length} pages`)
            return reply({ created: files.length, replaced: 0, leftOut: 0, changeId: null })
        }
    }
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
    if (pathname.endsWith('/voice/options')) return reply({ listen: voice, speak: voice, live: voice, limits: {} })
    if (pathname.endsWith('/voice/transcribe')) {
        const parts = []
        for await (const part of request) parts.push(part)
        // 48 bytes hold one millisecond.
        console.log(`transcribed ${Math.floor(Buffer.concat(parts).length / 48)} ms`)
        return reply({ text: 'Is the southern loop open?' })
    }
    if (pathname.endsWith('/voice/speak')) {
        console.log('spoken')
        response.writeHead(200, { 'Content-Type': 'audio/wav' })
        return response.end(wav(3))
    }
    if (pathname === `${chat}/call/capabilities`) return reply({ videoAvailable: true })
    if (pathname === `${chat}/call`) return reply({ title: 'Open a call over a socket.' }, 426)
    if (pathname.endsWith('/stream')) {
        events(response)
        signals.add(response)
        request.on('close', () => signals.delete(response))
        return
    }
    const run = pathname.match(/\/runs\/([^/]+)(\/events)?$/)
    if (run) return run[2] ? answer(run[1], response) : reply({ id: run[1], botId: bots[0].id, status: runs.get(run[1]) ?? 'completed', lastEventSeq: 0 })
    for (const thread of threads) {
        if (pathname.endsWith(thread.id) || pathname.endsWith(`${thread.botId}/main-thread`)) return reply(thread)
    }
    return reply([])
})

// A flat picture with a grid, so a stretched or stale one is easy to see.
function png(width, height) {
    const rows = Buffer.alloc((width * 3 + 1) * height)
    for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
        rows.set(x % 80 < 2 || y % 80 < 2 ? [240, 240, 240] : [30, 60 + (y * 120) / height, 110], y * (width * 3 + 1) + 1 + x * 3)
    }
    const chunk = (type, data) => {
        const body = Buffer.concat([Buffer.from(type), data])
        const out = Buffer.alloc(body.length + 8)
        out.writeUInt32BE(data.length)
        body.copy(out, 4)
        out.writeUInt32BE(crc32(body), body.length + 4)
        return out
    }
    const header = Buffer.alloc(13)
    header.writeUInt32BE(width)
    header.writeUInt32BE(height, 4)
    header.set([8, 2, 0, 0, 0], 8)
    return Buffer.concat([Buffer.from('89504e470d0a1a0a', 'hex'), chunk('IHDR', header), chunk('IDAT', deflateSync(rows)), chunk('IEND', Buffer.alloc(0))])
}

function frame(data) {
    const body = Buffer.isBuffer(data) ? data : Buffer.from(JSON.stringify(data))
    const head = Buffer.alloc(body.length < 126 ? 2 : body.length < 65536 ? 4 : 10)
    head[0] = Buffer.isBuffer(data) ? 0x82 : 0x81
    if (head.length === 2) head[1] = body.length
    else if (head.length === 4) {
        head[1] = 126
        head.writeUInt16BE(body.length, 2)
    } else {
        head[1] = 127
        head.writeBigUInt64BE(BigInt(body.length), 2)
    }
    return Buffer.concat([head, body])
}

/** Calls `receive` with each whole text message or binary body a client sends. */
function listen(socket, receive) {
    let rest = Buffer.alloc(0)
    socket.on('error', () => {})
    socket.on('data', (part) => {
        rest = Buffer.concat([rest, part])
        while (rest.length >= 6) {
            const short = rest[1] & 127
            const start = short === 126 ? 4 : short === 127 ? 10 : 2
            if (rest.length < start + 4) return
            const length = short === 126 ? rest.readUInt16BE(2) : short === 127 ? Number(rest.readBigUInt64BE(2)) : short
            if (rest.length < start + 4 + length) return
            const mask = rest.subarray(start, start + 4)
            const body = Buffer.from(rest.subarray(start + 4, start + 4 + length)).map((byte, index) => byte ^ mask[index % 4])
            const kind = rest[0] & 15
            rest = rest.subarray(start + 4 + length)
            if (kind === 8) return socket.end(Buffer.from([0x88, 0]))
            if (kind === 1) receive(JSON.parse(body.toString()))
            if (kind === 2) receive(body)
        }
    })
}

function sandboxScreen(socket) {
    const show = (width, height) => {
        const size = Buffer.from([2, width >> 8, width & 255, height >> 8, height & 255])
        socket.write(frame(Buffer.concat([size, png(width, height)])))
    }
    listen(socket, (message) => {
        if (message.type === 'control') {
            console.log(`screen control ${message.on}`)
            socket.write(frame({ type: 'control', on: message.on }))
            // The screen changes its size while the person has it.
            if (message.on) show(1024, 768)
            return
        }
        console.log(`screen ${JSON.stringify(message)}`)
        socket.write(frame({ type: 'ok' }))
    })
    socket.write(frame({ type: 'ready' }))
    show(800, 600)
}

const tone = (seconds) => Buffer.from(Int16Array.from({ length: seconds * 24000 }, (_, at) => Math.sin(at / 12) * 3000).buffer)

function wav(seconds) {
    const sound = tone(seconds)
    const head = Buffer.alloc(44)
    head.write('RIFF')
    head.writeUInt32LE(sound.length + 36, 4)
    head.write('WAVEfmt ', 8)
    head.writeUInt32LE(16, 16)
    head.writeUInt16LE(1, 20)
    head.writeUInt16LE(1, 22)
    head.writeUInt32LE(24000, 24)
    head.writeUInt32LE(48000, 28)
    head.writeUInt16LE(2, 32)
    head.writeUInt16LE(16, 34)
    head.write('data', 36)
    head.writeUInt32LE(sound.length, 40)
    return Buffer.concat([head, sound])
}

function call(socket, video) {
    let heard = false
    let faces
    const said = new Set()
    const show = () => {
        let count = 0
        faces ??= setInterval(() => {
            // Ten pictures a second. The color changes every half second, and the shape after twelve.
            const shape = count < 120 ? 'wide' : 'tall'
            if (count === 120) console.log('call faces are tall now')
            const picture = readFileSync(join(process.env.SAMPLE_FACES, `${shape}-${['Red', 'Green', 'Blue'][Math.floor(count / 5) % 3]}.jpg`))
            const head = Buffer.from('4452564600 01face00 00000000'.replaceAll(' ', ''), 'hex')
            head.writeInt32LE(picture.length, 9)
            socket.write(frame(Buffer.concat([head, picture])))
            count++
        }, 100)
    }
    socket.on('close', () => {
        clearInterval(faces)
        console.log('call closed')
    })
    listen(socket, (message) => {
        if (Buffer.isBuffer(message)) {
            if (heard) return
            heard = true
            console.log('call heard the microphone')
            socket.write(frame({ type: 'person_started' }))
            socket.write(frame({ type: 'person_said', text: 'Is the southern loop open?' }))
            socket.write(frame({ type: 'bot_saying', text: 'The southern loop is open.' }))
            socket.write(frame(tone(1)))
            socket.write(frame({ type: 'bot_said', text: 'The southern loop is open.' }))
            return
        }
        if (!said.has(message.type)) console.log(`call ${message.type}`)
        said.add(message.type)
        if (message.type === 'video_on') show()
        if (message.type === 'video_off') {
            clearInterval(faces)
            faces = undefined
        }
        if (message.type === 'hangup') socket.end(Buffer.from([0x88, 0]))
    })
    socket.write(frame({ type: 'ready' }))
    if (video) show()
}

server.on('upgrade', (request, socket) => {
    const { pathname, searchParams } = new URL(request.url, 'http://127.0.0.1')
    const screen = pathname.endsWith('/sandbox/screen/stream')
    if (request.headers.authorization !== `Bearer ${token}` || !screen && pathname !== `${chat}/call`) return socket.destroy()
    const accept = createHash('sha1').update(request.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64')
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`)
    if (screen) sandboxScreen(socket)
    else call(socket, searchParams.has('avatar'))
})
server.listen(Number(process.argv[2]), '127.0.0.1', () => console.log('ready'))
