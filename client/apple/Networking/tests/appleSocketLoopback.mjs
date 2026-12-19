import { spawn } from 'node:child_process'
import assert from 'node:assert/strict'
import { createAppleCallConnect } from '../../../src/appleCallSocket.ts'
import { listenCallSocket } from './socket-server.mjs'

const helper = process.argv[2]
if (!helper) throw new Error('Pass the compiled DroverSocketOnce helper.')

function nativeFromHelper() {
    const child = spawn(helper, [], { stdio: ['pipe', 'pipe', 'pipe'] })
    let buffer = ''
    const pending = []
    const inbox = []
    const waiters = []
    child.stdout.on('data', (chunk) => {
        buffer += chunk.toString('utf8')
        for (;;) {
            const cut = buffer.indexOf('\n')
            if (cut < 0) break
            const line = buffer.slice(0, cut)
            buffer = buffer.slice(cut + 1)
            const parsed = JSON.parse(line)
            if (parsed.event === 'message' || parsed.event === 'error') {
                const waiter = waiters.shift()
                if (waiter) {
                    if (parsed.event === 'error') waiter.reject(new Error(parsed.error))
                    else waiter.resolve(parsed)
                } else inbox.push(parsed)
                continue
            }
            const waiter = pending.shift()
            if (!waiter) continue
            if (parsed.error) waiter.reject(new Error(parsed.error))
            else waiter.resolve(parsed)
        }
    })
    const send = (payload) =>
        new Promise((resolve, reject) => {
            pending.push({ resolve, reject })
            child.stdin.write(JSON.stringify(payload) + '\n')
        })
    return {
        open: (request) => send({ op: 'open', ...request }),
        send: (request) => send({ op: 'send', ...request }),
        receive() {
            if (inbox.length) {
                const next = inbox.shift()
                if (next.event === 'error') return Promise.reject(new Error(next.error))
                return Promise.resolve(next)
            }
            return new Promise((resolve, reject) => waiters.push({ resolve, reject }))
        },
        close: async (id) => {
            try {
                await send({ op: 'close', id })
            } catch {
                // Closing twice is safe.
            }
            child.stdin.end()
        },
    }
}

const server = await listenCallSocket(async (peer, req) => {
    assert.equal(req.headers.authorization, 'Bearer live-token')
    assert.equal(req.headers.origin, undefined)
    peer.sendText(JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }))
    const first = await peer.receive()
    assert.equal(first.text, '{"type":"hangup"}')
    peer.close()
})

try {
    const connect = createAppleCallConnect(nativeFromHelper())
    const scope = {
        origin: server.origin,
        accountId: 'user-1',
        spaceId: 'space-a',
        threadId: 'thread-1',
        mode: 'device',
        head: 'apple',
        bearer: async () => 'live-token',
        cookie: () => null,
        current: () => true,
    }
    const url = `${server.wsOrigin}/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1`
    const socket = await connect(url, scope)
    const messages = []
    await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('The socket stayed quiet.')), 5000)
        socket.subscribe({
            message(data) {
                messages.push(data)
                if (typeof data === 'string' && data.includes('ready')) {
                    socket.send('{"type":"hangup"}')
                    socket.close()
                    clearTimeout(timer)
                    resolve()
                }
            },
            close() {
                clearTimeout(timer)
                resolve()
            },
        })
    })
    assert.equal(typeof messages[0], 'string')
    assert.match(messages[0], /ready/)
    assert.equal(JSON.stringify(messages).includes('live-token'), false)
} finally {
    await server.close()
}
