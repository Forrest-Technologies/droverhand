import { spawn } from 'node:child_process'
import { listenCallSocket } from './socket-server.mjs'

const helper = process.argv[2]
if (!helper) throw new Error('Pass the compiled DroverSocketCheck helper.')

const server = await listenCallSocket(async (peer) => {
    peer.sendText(JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }))
    peer.sendBinary(Uint8Array.from([1, 0, 2, 0]))
    await peer.receive()
    await peer.receive()
    peer.close()
})

try {
    const child = spawn(helper, [], {
        stdio: 'inherit',
        env: { ...process.env, DROVER_SOCKET_ORIGIN: server.wsOrigin },
    })
    const code = await new Promise((resolve, reject) => {
        child.on('error', reject)
        child.on('close', resolve)
    })
    if (code !== 0) process.exit(code ?? 1)
    const handshake = server.seen[0]
    if (!handshake) throw new Error('The native socket never reached the server.')
    if (handshake.authorization !== 'Bearer socket-token') {
        throw new Error('The native socket did not send the bearer.')
    }
    if (handshake.origin) throw new Error('The native socket sent an Origin header.')
} finally {
    await server.close()
}
