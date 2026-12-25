// Loopback OpenAI-compatible sample model for the Duo live simulator stack.
// Two labeled models so a thread override can be observed. No key, no network.
import http from 'node:http'

export const sampleModelId = 'sample-1854-duo-model'
export const sampleAltModelId = 'sample-1854-duo-alt'
export const sampleReply = 'Sample 1854 duo reply'
export const sampleAltReply = 'Sample 1854 duo alt reply'

export async function startDuoSampleModel(respond) {
    const hits = []
    const server = http.createServer((req, res) => {
        const url = new URL(req.url ?? '/', 'http://127.0.0.1')
        hits.push({ method: req.method, path: url.pathname })
        if (req.method === 'GET' && (url.pathname === '/v1/models' || url.pathname === '/models')) {
            json(res, 200, {
                object: 'list',
                data: [
                    { id: sampleModelId, object: 'model', owned_by: 'sample-1854-duo' },
                    { id: sampleAltModelId, object: 'model', owned_by: 'sample-1854-duo' },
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
                .then(async (body) => {
                    const model = body && typeof body === 'object' && typeof body.model === 'string' ? body.model : sampleModelId
                    const content = model === sampleAltModelId ? sampleAltReply : sampleReply
                    const reply = respond ? await respond(body) : { content }
                    const stream = body && typeof body === 'object' && body.stream === true
                    if (stream) {
                        streamReply(res, model, reply)
                        return
                    }
                    json(res, 200, completion(model, reply))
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
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function completion(model, reply) {
    return {
        id: 'chatcmpl-sample-1854-duo',
        object: 'chat.completion',
        created: 1794400000,
        model,
        choices: [
            {
                index: 0,
                finish_reason: reply.tool_calls ? 'tool_calls' : 'stop',
                message: { role: 'assistant', ...reply },
            },
        ],
        usage: { prompt_tokens: 12, completion_tokens: 4, total_tokens: 16 },
    }
}

function streamReply(res, model, reply) {
    res.writeHead(200, {
        'content-type': 'text/event-stream',
        'cache-control': 'no-cache',
    })
    const chunks = [
        chunk(model, { role: 'assistant', content: '' }, null),
        chunk(model, reply, null),
        chunk(model, {}, reply.tool_calls ? 'tool_calls' : 'stop'),
        {
            id: 'chatcmpl-sample-1854-duo',
            object: 'chat.completion.chunk',
            created: 1794400000,
            model,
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

function chunk(model, delta, finish) {
    return {
        id: 'chatcmpl-sample-1854-duo',
        object: 'chat.completion.chunk',
        created: 1794400000,
        model,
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
