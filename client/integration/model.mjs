// Local OpenAI-compatible model for the shared-client smoke. It answers only on loopback
// and always returns the same labeled sample reply. No key, no network, no provider account.
import { createHash } from 'node:crypto'
import http from 'node:http'

export const sampleModelId = 'sample-1854-model'
export const sampleAltModelId = 'sample-1854-model-alt'
export const sampleReply = 'Sample 1854 reply'
export const sampleFailPrompt = 'Sample 1854 fail'

export async function startSampleModel() {
    const hits = []
    const state = { refuseFailPrompt: false }
    const server = http.createServer((req, res) => {
        const url = new URL(req.url ?? '/', 'http://127.0.0.1')
        const authHash = req.headers.authorization ? bearerHash(req.headers.authorization) : null
        hits.push({ method: req.method, path: url.pathname, authHash })
        if (req.method === 'GET' && (url.pathname === '/v1/models' || url.pathname === '/models')) {
            json(res, 200, {
                object: 'list',
                data: [
                    { id: sampleModelId, object: 'model', owned_by: 'sample-1854' },
                    { id: sampleAltModelId, object: 'model', owned_by: 'sample-1854' },
                ],
            })
            return
        }
        if (req.method === 'POST' && url.pathname === '/api/show') {
            json(res, 404, { error: 'Not found' })
            return
        }
        if (req.method === 'POST' && (url.pathname === '/v1/chat/completions' || url.pathname === '/chat/completions')) {
            readBody(req)
                .then((body) => {
                    if (state.refuseFailPrompt && lastUserText(body).includes(sampleFailPrompt)) {
                        json(res, 500, { error: { message: 'Sample 1854 model refused this labeled prompt.' } })
                        return
                    }
                    const stream = body && typeof body === 'object' && body.stream === true
                    if (stream) {
                        streamReply(res)
                        return
                    }
                    json(res, 200, completion())
                })
                .catch(() => {
                    json(res, 400, { error: { message: 'Invalid sample model request.' } })
                })
            return
        }
        json(res, 404, { error: { message: `No sample route for ${req.method} ${url.pathname}` } })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = server.address()
    const origin = `http://127.0.0.1:${address.port}`
    return {
        origin,
        baseUrl: `${origin}/v1`,
        hits,
        hasBearerHit(key, targetPath = '/v1/models') {
            const expected = bearerHash(`Bearer ${key}`)
            return hits.some((hit) => hit.path === targetPath && hit.authHash === expected)
        },
        get refuseFailPrompt() {
            return state.refuseFailPrompt
        },
        set refuseFailPrompt(value) {
            state.refuseFailPrompt = value === true
        },
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function bearerHash(value) {
    return createHash('sha256').update(value).digest('hex')
}

function lastUserText(body) {
    if (!body || typeof body !== 'object' || !Array.isArray(body.messages)) return ''
    for (let index = body.messages.length - 1; index >= 0; index -= 1) {
        const item = body.messages[index]
        if (item?.role === 'user' && typeof item.content === 'string') return item.content
    }
    return ''
}

function completion() {
    return {
        id: 'chatcmpl-sample-1854',
        object: 'chat.completion',
        created: 1794400000,
        model: sampleModelId,
        choices: [
            {
                index: 0,
                finish_reason: 'stop',
                message: { role: 'assistant', content: sampleReply },
            },
        ],
        usage: { prompt_tokens: 12, completion_tokens: 4, total_tokens: 16 },
    }
}

function streamReply(res) {
    res.writeHead(200, {
        'content-type': 'text/event-stream',
        'cache-control': 'no-cache',
    })
    const chunks = [
        chunk({ role: 'assistant', content: '' }, null),
        chunk({ content: sampleReply }, null),
        chunk({}, 'stop'),
        {
            id: 'chatcmpl-sample-1854',
            object: 'chat.completion.chunk',
            created: 1794400000,
            model: sampleModelId,
            choices: [],
            usage: { prompt_tokens: 12, completion_tokens: 4, total_tokens: 16 },
        },
    ]
    for (const item of chunks) {
        res.write(`data: ${JSON.stringify(item)}\n\n`)
    }
    res.write('data: [DONE]\n\n')
    res.end()
}

function chunk(delta, finish) {
    return {
        id: 'chatcmpl-sample-1854',
        object: 'chat.completion.chunk',
        created: 1794400000,
        model: sampleModelId,
        choices: [{ index: 0, delta, finish_reason: finish }],
    }
}

function json(res, status, value) {
    res.writeHead(status, { 'content-type': 'application/json' })
    res.end(JSON.stringify(value))
}

function readBody(req) {
    return new Promise((resolve, reject) => {
        const parts = []
        req.on('data', (part) => parts.push(part))
        req.on('end', () => {
            const text = Buffer.concat(parts).toString()
            if (!text) {
                resolve(undefined)
                return
            }
            try {
                resolve(JSON.parse(text))
            } catch (error) {
                reject(error)
            }
        })
        req.on('error', reject)
    })
}
