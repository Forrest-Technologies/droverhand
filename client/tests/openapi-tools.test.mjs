import test from 'node:test'
import assert from 'node:assert/strict'
import { handleToolConnections } from '../src/toolConnectionHandlers.ts'
import { readApiPreview } from '../src/openapiDocument.ts'

const space = '99999999-9999-4999-8999-999999999999'
const connection = '22222222-2222-4222-8222-222222222222'

function preview() {
    return {
        title: 'Pets',
        servers: ['https://pets.example.test'],
        headerName: 'Authorization',
        operations: [
            {
                key: 'GET /pets', method: 'GET', path: '/pets', summary: 'List pets',
                supported: true, claimsReadOnly: true, problem: null, picked: true, sensitivity: 'read',
            },
            {
                key: 'POST /pets', method: 'POST', path: '/pets', summary: 'Create a pet',
                supported: true, claimsReadOnly: false, problem: null, picked: false, sensitivity: 'write',
            },
        ],
    }
}

test('preview keeps read operations picked and never sends a credential back', async () => {
    const calls = []
    const http = {
        spaceId: space,
        request: async (method, path, body) => {
            calls.push({ method, path, body })
            return { status: 200, value: preview() }
        },
    }
    const body = await handleToolConnections(http, 'previewApiDocument', {
        document: '{"openapi":"3.0.3"}',
    })
    assert.equal(body.operations[0].picked, true)
    assert.equal(body.operations[0].sensitivity, 'read')
    assert.equal(body.operations[1].picked, false)
    assert.equal(JSON.stringify(body).includes('secret'), false)
    assert.deepEqual(calls, [{
        method: 'POST',
        path: `/api/spaces/${space}/tool-connections/api-documents/preview`,
        body: { document: '{"openapi":"3.0.3"}' },
    }])
})

test('create sends only the confirmed host and picked operations', async () => {
    const calls = []
    const http = {
        spaceId: space,
        request: async (method, path, body) => {
            calls.push({ method, path, body })
            return {
                status: 201,
                value: {
                    connection: {
                        id: connection, name: 'Pets', slug: 'pets', url: 'https://pets.example.test',
                        authKind: 'none', trust: 'untrusted', protocolMode: 'automatic', status: 'ready',
                        negotiatedProtocol: 'openapi', lastListedAt: null, lastError: null, signInScope: 'space',
                    },
                    tools: [],
                    problem: null,
                },
            }
        },
    }
    await handleToolConnections(http, 'createApiDocument', {
        name: 'Pets',
        baseUrl: 'https://pets.example.test',
        document: '{"openapi":"3.0.3"}',
        operations: [{ key: 'GET /pets', sensitivity: 'read' }],
        headerValue: 'Bearer secret-token',
        headerName: 'Authorization',
    })
    assert.equal(calls[0].path, `/api/spaces/${space}/tool-connections/api-documents`)
    assert.equal(calls[0].body.baseUrl, 'https://pets.example.test')
    assert.deepEqual(calls[0].body.operations, [{ key: 'GET /pets', sensitivity: 'read' }])
    assert.equal(calls[0].body.headerValue, 'Bearer secret-token')
})

test('readApiPreview refuses a body that is not an operation list', () => {
    assert.throws(() => readApiPreview({ title: 'Pets' }))
})
