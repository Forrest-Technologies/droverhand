import crypto from 'node:crypto'
import http from 'node:http'

const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

export async function listenCallSocket(handler) {
    const seen = []
    const server = http.createServer((req, res) => {
        res.writeHead(426, { 'content-type': 'application/problem+json' })
        res.end(JSON.stringify({ title: 'Open a live call as a WebSocket.', status: 426 }))
    })
    server.on('upgrade', (req, socket, head) => {
        const key = req.headers['sec-websocket-key']
        if (typeof key !== 'string') {
            socket.destroy()
            return
        }
        seen.push({
            url: req.url,
            authorization: req.headers.authorization ?? null,
            origin: req.headers.origin ?? null,
            cookie: req.headers.cookie ?? null,
        })
        const accept = crypto.createHash('sha1').update(key + GUID).digest('base64')
        socket.write(
            'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' +
                accept +
                '\r\n\r\n',
        )
        if (head?.length) socket.unshift(head)
        const peer = wrap(socket)
        Promise.resolve(handler(peer, req, seen)).catch(() => peer.close())
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const { port } = server.address()
    return {
        origin: `http://127.0.0.1:${port}`,
        wsOrigin: `ws://127.0.0.1:${port}`,
        seen,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function wrap(socket) {
    const pending = []
    let buffer = Buffer.alloc(0)
    let closed = false
    const waiters = []

    const push = (message) => {
        const waiter = waiters.shift()
        if (waiter) waiter(message)
        else pending.push(message)
    }

    socket.on('data', (chunk) => {
        buffer = Buffer.concat([buffer, chunk])
        for (;;) {
            const frame = readFrame(buffer)
            if (!frame) break
            buffer = frame.rest
            if (frame.opcode === 0x8) {
                closed = true
                socket.end()
                push(null)
                return
            }
            if (frame.opcode === 0x1) push({ text: frame.payload.toString('utf8') })
            else if (frame.opcode === 0x2) push({ data: frame.payload })
        }
    })
    socket.on('close', () => {
        closed = true
        push(null)
    })
    socket.on('error', () => {
        closed = true
        push(null)
    })

    return {
        sendText(text) {
            socket.write(encodeFrame(0x1, Buffer.from(text, 'utf8')))
        },
        sendBinary(bytes) {
            socket.write(encodeFrame(0x2, Buffer.from(bytes)))
        },
        receive() {
            if (pending.length) return Promise.resolve(pending.shift())
            if (closed) return Promise.resolve(null)
            return new Promise((resolve) => waiters.push(resolve))
        },
        close() {
            if (closed) return
            closed = true
            try {
                socket.write(encodeFrame(0x8, Buffer.alloc(0)))
            } catch {
                // The peer already went away.
            }
            socket.end()
        },
    }
}

function encodeFrame(opcode, payload) {
    const length = payload.length
    let header
    if (length < 126) {
        header = Buffer.alloc(2)
        header[1] = length
    } else if (length < 65536) {
        header = Buffer.alloc(4)
        header[1] = 126
        header.writeUInt16BE(length, 2)
    } else {
        header = Buffer.alloc(10)
        header[1] = 127
        header.writeBigUInt64BE(BigInt(length), 2)
    }
    header[0] = 0x80 | opcode
    return Buffer.concat([header, payload])
}

function readFrame(buffer) {
    if (buffer.length < 2) return null
    const opcode = buffer[0] & 0x0f
    const masked = (buffer[1] & 0x80) !== 0
    let length = buffer[1] & 0x7f
    let offset = 2
    if (length === 126) {
        if (buffer.length < 4) return null
        length = buffer.readUInt16BE(2)
        offset = 4
    } else if (length === 127) {
        if (buffer.length < 10) return null
        length = Number(buffer.readBigUInt64BE(2))
        offset = 10
    }
    const maskLength = masked ? 4 : 0
    if (buffer.length < offset + maskLength + length) return null
    let payload = buffer.subarray(offset + maskLength, offset + maskLength + length)
    if (masked) {
        const mask = buffer.subarray(offset, offset + 4)
        payload = Buffer.from(payload)
        for (let i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4]
    }
    return { opcode, payload, rest: buffer.subarray(offset + maskLength + length) }
}
