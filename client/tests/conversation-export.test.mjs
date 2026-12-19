import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { conversationExportActions, conversationExportLimit, exportConversation } from '../src/conversationExport.ts'

const ids = {
    thread: '16161616-1616-4161-8161-161616161616',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function ownerSession() {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'member' },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
        ],
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

function markdown(body, name = 'Helper conversation 2026-12-18.md') {
    return new Response(body, {
        status: 200,
        headers: {
            'content-type': 'text/markdown; charset=utf-8',
            'content-disposition': `attachment; filename="${name}"`,
        },
    })
}

async function signedIn(fetchImpl, extras = {}) {
    const saved = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: fetchImpl,
        files: {
            pick: async () => null,
            save: async (file) => {
                saved.push(file)
            },
        },
        ...extras,
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, saved }
}

test('export saves a bounded conversation file and returns a receipt', async () => {
    for (const action of conversationExportActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space }
    const { request, saved } = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (parsed.pathname === `/api/spaces/${ids.space}/threads/${ids.thread}/export`) {
            assert.equal(init.method, 'GET')
            assert.equal(parsed.searchParams.get('format'), 'markdown')
            return markdown('# Helper\n\nSaffron and salt.\n')
        }
        throw new Error(`unexpected ${init.method} ${parsed.pathname}`)
    })
    const receipt = await request('export', { ...scope, thread: ids.thread, format: 'markdown' })
    assert.equal(receipt, 'Saved Helper conversation 2026-12-18.md.')
    assert.equal(saved.length, 1)
    assert.equal(saved[0].name, 'Helper conversation 2026-12-18.md')
    assert.equal(saved[0].contentType, 'text/markdown')
    assert.equal(new TextDecoder().decode(saved[0].bytes), '# Helper\n\nSaffron and salt.\n')
    assert.equal(typeof receipt, 'string')
    assert.equal(receipt.includes('Saffron'), false)
})

test('JSON export uses the json format and a fallback name', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const { request, saved } = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (parsed.pathname === `/api/spaces/${ids.space}/threads/${ids.thread}/export`) {
            assert.equal(parsed.searchParams.get('format'), 'json')
            return new Response('{"version":1}', {
                status: 200,
                headers: { 'content-type': 'application/json; charset=utf-8' },
            })
        }
        throw new Error(`unexpected ${init.method} ${parsed.pathname}`)
    })
    const receipt = await request('export', { ...scope, thread: ids.thread, format: 'json' })
    assert.equal(receipt, 'Saved conversation.json.')
    assert.equal(saved[0].contentType, 'application/json')
})

test('export refuses another space, a missing save port, oversize files, and server refusals', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    await assert.rejects(
        signedIn(async (url) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json(ownerSession())
            throw new Error(`unexpected ${path}`)
        }, { files: { pick: async () => null } }).then(({ request }) => request('export', { ...scope, thread: ids.thread })),
        /cannot save the conversation/,
    )
    const { request } = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (parsed.pathname === `/api/spaces/${ids.space}/threads/${ids.thread}/export`) {
            if (parsed.searchParams.get('format') === 'json') {
                return new Response('too big', {
                    status: 200,
                    headers: {
                        'content-type': 'application/json',
                        'content-length': String(conversationExportLimit + 1),
                    },
                })
            }
            return problem(404, 'Not Found')
        }
        throw new Error(`unexpected ${init.method} ${parsed.pathname}`)
    })
    await assert.rejects(request('export', { ...scope, space: 'outside', thread: ids.thread }), /another space/)
    await assert.rejects(request('export', { ...scope, thread: ids.thread, format: 'pdf' }), /markdown/)
    await assert.rejects(request('export', { ...scope, thread: ids.thread, format: 'markdown' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    await assert.rejects(request('export', { ...scope, thread: ids.thread, format: 'json' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 413)
        return true
    })
})

test('a space change during export does not save the file', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const { request, saved } = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (parsed.pathname === `/api/spaces/${ids.space}/threads/${ids.thread}/export`) {
            await held
            return markdown('secret from the first space')
        }
        if (parsed.pathname === `/api/spaces/${ids.otherSpace}/threads/${ids.thread}/summary`) {
            return Response.json({ text: null, messagesCovered: 0, updatedAt: null, serverWrites: true })
        }
        throw new Error(`unexpected ${init.method} ${parsed.pathname}`)
    })
    const pending = request('export', { ...scope, thread: ids.thread, format: 'markdown' })
    const switched = request('summary', { ...other, thread: ids.thread })
    release()
    await assert.rejects(pending, /session changed/)
    await switched
    assert.equal(saved.length, 0)
})

test('the export handler stays on the bound origin and never returns the file text', async () => {
    const saved = []
    const gateway = {
        scope: () => ({
            origin: 'https://example.com',
            userId: 'owner',
            email: 'owner@example.com',
            spaceId: ids.space,
            generation: 1,
        }),
        onReset: () => () => {},
        authorize: async () => ({ bearer: null, cookie: null, antiforgery: 'token', credentials: 'include' }),
        fetch: async (url) => {
            assert.equal(new URL(url).origin, 'https://example.com')
            const bytes = new TextEncoder().encode('kept on the device')
            return {
                ok: true,
                status: 200,
                type: 'basic',
                headers: { get: (name) => (name === 'content-type' ? 'text/markdown' : name === 'content-disposition' ? 'attachment; filename="../escape.md"' : null) },
                text: async () => 'kept on the device',
                bytes: async () => bytes,
            }
        },
    }
    const receipt = await exportConversation(gateway, { pick: async () => null, save: async (file) => saved.push(file) }, {
        thread: ids.thread,
        format: 'markdown',
    })
    assert.equal(receipt, 'Saved escape.md.')
    assert.equal(saved[0].name, 'escape.md')
    assert.equal(receipt.includes('kept on the device'), false)
})
