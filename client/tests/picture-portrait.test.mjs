import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { pictureActions } from '../src/pictureHandlers.ts'
import { pictureType, portraitPicture, readPictureBytes } from '../src/picture.ts'
import { memoryStore } from '../src/session.ts'
import { StaleDefinition } from '../src/botDefinition.ts'

const password = 'correct-horse-battery'
const space = '11111111-1111-4111-8111-111111111111'
const otherSpace = '44444444-4444-4444-8444-444444444444'
const bot = '22222222-2222-4222-8222-222222222222'
const fileId = '33333333-3333-4333-8333-333333333333'
const nextFile = '55555555-5555-4555-8555-555555555555'
const connection = '66666666-6666-4666-8666-666666666666'
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: otherSpace, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

const png = Uint8Array.from(
    Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
        'base64',
    ),
)
const gif = Uint8Array.from([0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00])
const html = Uint8Array.from(Buffer.from('<html></html>'))

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function raw(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => resolve(Buffer.concat(chunks)))
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', headers = {} } = {}) {
    res.writeHead(status, { 'content-type': type, ...headers })
    if (status === 204) {
        res.end()
        return
    }
    res.end(typeof value === 'string' || Buffer.isBuffer(value) || value instanceof Uint8Array ? value : JSON.stringify(value))
}

function detail(overrides = {}) {
    return {
        id: bot,
        name: 'Scout',
        handle: 'scout',
        handleChosen: false,
        avatar: { emoji: null, fileId, sheetFileId: null, sheet: null, liveFace: false },
        descriptionForBots: 'Watches the ridge',
        instructions: 'Be brief.',
        modelConnectionId: connection,
        model: 'night-planner',
        modelSettings: {
            temperature: 0.7,
            maxOutputTokens: 4096,
            reasoningEffort: 'low',
            webSearch: 'off',
            structuredOutput: false,
            fallbacks: [],
            useSpaceFallbacks: true,
        },
        memorySettings: {
            enabled: false,
            compaction: 'summarization',
            compactAtTokens: null,
            compactAtPercent: null,
            keepRecentMessages: 6,
            maxNoteCharacters: 2000,
            maxNotesCharacters: 20000,
        },
        sandboxPolicy: 'private',
        sandboxSettings: {
            network: 'off',
            allowedHosts: [],
            idleTimeoutMinutes: null,
            desktop: false,
            screenReader: null,
            size: 'standard',
            cpu: null,
            memoryMb: 2048,
        },
        sandboxSharedWith: [],
        status: 'active',
        parentBotId: null,
        depth: 0,
        buildLimits: { maxChildren: null, maxDepthBelow: null },
        runLimits: { maxSteps: 20, maxTokens: null, maxDelegations: 2, maxJudgedChecks: 4 },
        createdByUserId: null,
        createdByBotId: null,
        acceptsBotRequests: true,
        suggestRules: true,
        initiativeAllowed: true,
        voice: null,
        ignoresSpaceInstructions: false,
        approvalLevel: 'space',
        simliFaceId: null,
        talkingAvatarId: null,
        ...overrides,
    }
}

function defaults() {
    return {
        defaults: {
            modelConnectionId: connection,
            model: 'night-planner',
            memoryEnabled: false,
            memoryChangeable: true,
            voice: null,
            sandboxPolicy: 'none',
            sandboxNetwork: 'off',
            sandboxDesktop: false,
            sandboxChangeable: true,
            maxSteps: null,
            maxTokens: null,
            maxDelegations: null,
            limitsChangeable: true,
        },
        openNetworkAllowed: false,
        desktopAllowed: false,
    }
}

async function signedIn(server, extras = {}) {
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        files: extras.files,
        timeoutMs: extras.timeoutMs,
    })
    await request('login', { address: server.origin, email: user.email, password })
    return request
}

function pictureServer(state = {}) {
    const seen = []
    const files = state.files ?? { [fileId]: png }
    return listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const body = req.method === 'GET' || req.method === 'HEAD' ? Buffer.alloc(0) : await raw(req)
        const record = { method: req.method, path: url.pathname + url.search, headers: req.headers, body }
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            send(res, 200, user)
            return
        }
        if (req.headers.authorization !== 'Bearer access-1') {
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        seen.push(record)
        if (url.pathname === `/api/spaces/${space}/files/rules` || url.pathname === `/api/spaces/${otherSpace}/files/rules`) {
            send(res, 200, { maxFileBytes: state.maxFileBytes ?? 1024 * 1024 })
            return
        }
        const fileMatch = url.pathname.match(new RegExp(`^/api/spaces/(${space}|${otherSpace})/files/([0-9a-f-]{36})$`))
        if (fileMatch && req.method === 'GET') {
            const bytes = files[fileMatch[2]]
            if (!bytes || fileMatch[1] !== (state.fileSpace ?? space)) {
                send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, Buffer.from(bytes), { type: 'image/png' })
            return
        }
        if (url.pathname === `/api/spaces/${space}/bot-defaults`) {
            send(res, 200, defaults())
            return
        }
        if (url.pathname === `/api/spaces/${space}/bots/${bot}/definition`) {
            if (req.method === 'PUT') {
                const payload = JSON.parse(body.toString() || '{}')
                if (state.failPut) {
                    send(res, 409, { title: 'This bot changed somewhere else. Reload it before saving.' }, { type: 'application/problem+json' })
                    return
                }
                state.writes = [...(state.writes ?? []), payload]
                const current = state.detail ?? detail()
                const file = payload.avatar && 'fileId' in payload.avatar ? payload.avatar.fileId : current.avatar.fileId
                state.detail = { ...current, avatar: { ...current.avatar, fileId: file } }
                send(res, 200, state.detail)
                return
            }
            send(res, 200, state.detail ?? detail())
            return
        }
        if (url.pathname === `/api/spaces/${space}/bots/${bot}/look/picture` && req.method === 'POST') {
            state.uploads = [...(state.uploads ?? []), body]
            send(res, 201, { id: nextFile, name: 'bot-picture.png', contentType: 'image/png', kind: 'image', size: body.length })
            return
        }
        if (url.pathname === `/api/spaces/${space}/bots/${bot}/look/files/${nextFile}` && req.method === 'DELETE') {
            state.rollbacks = (state.rollbacks ?? 0) + 1
            send(res, 204, '')
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    }).then((server) => ({ ...server, seen, state }))
}

test('picture bytes become a data URI and portraits refuse GIF or HTML', () => {
    assert.equal(pictureType(png), 'image/png')
    assert.equal(readPictureBytes(png)?.width, 1)
    assert.equal('problem' in portraitPicture(gif), true)
    assert.equal('problem' in portraitPicture(html), true)
    assert.equal(portraitPicture(png).type, 'image/png')
})

test('picture and choosePortrait stay on the shared transport', async () => {
    for (const action of pictureActions) assert.equal(implementedActions.includes(action), true)
    const picks = []
    const server = await pictureServer()
    const request = await signedIn(server, {
        files: {
            async pick(options) {
                picks.push(options)
                return bytesHandle({ name: 'face.png', bytes: png, contentType: 'image/png', width: 1, height: 1 })
            },
        },
    })
    const scope = { account: user.email, space }
    try {
        const uri = await request('picture', { ...scope, file: fileId })
        assert.equal(uri.startsWith('data:image/png;base64,'), true)
        const again = await request('picture', { ...scope, file: fileId })
        assert.equal(again, uri)
        assert.equal(server.seen.filter((call) => call.path === `/api/spaces/${space}/files/${fileId}`).length, 1)
        assert.equal(await request('picture', { ...scope, file: nextFile }), null)

        const chosen = await request('choosePortrait', scope)
        assert.deepEqual(picks, [{ purpose: 'portrait' }])
        assert.equal(chosen.uri.startsWith('data:image/png;base64,'), true)
        assert.equal('problem' in chosen, false)
    } finally {
        await server.close()
    }
})

test('picture and portrait requests stay inside the signed-in space', async () => {
    const server = await pictureServer()
    const request = await signedIn(server, {
        files: {
            async pick() {
                return bytesHandle({ name: 'face.png', bytes: png, contentType: 'image/png' })
            },
        },
    })
    try {
        await assert.rejects(request('choosePortrait', { account: 'other@example.com', space }), /another account/)
        await assert.rejects(request('picture', { account: user.email, space: '99999999-9999-4999-8999-999999999999', file: fileId }), /another space/)
        const uri = await request('picture', { account: user.email, space, file: fileId })
        assert.equal(uri.startsWith('data:image/png;base64,'), true)
        assert.equal(await request('picture', { account: user.email, space: otherSpace, file: fileId }), null)
        assert.equal(server.seen.some((call) => call.path === `/api/spaces/${otherSpace}/files/${fileId}`), true)
        const chosen = await request('choosePortrait', { account: user.email, space })
        await assert.rejects(
            request('updateBot', {
                account: user.email,
                space: otherSpace,
                bot,
                saved: detail(),
                portrait: chosen.uri,
                previousFile: fileId,
            }),
            /Choose a picture first|another space|not available|Missing/,
        )
    } finally {
        await server.close()
    }
})

test('choosePortrait refuses unsafe files and a cancelled picker returns null', async () => {
    const server = await pictureServer({ maxFileBytes: 8 })
    let next = bytesHandle({ name: 'face.gif', bytes: gif, contentType: 'image/gif' })
    const request = await signedIn(server, {
        files: {
            async pick() {
                return next
            },
        },
    })
    const scope = { account: user.email, space }
    try {
        assert.deepEqual(await request('choosePortrait', scope), {
            problem: 'This file is larger than the most this server takes.',
        })
        next = bytesHandle({ name: 'face.gif', bytes: gif, contentType: 'image/gif' })
        const small = await pictureServer()
        const open = await signedIn(small, {
            files: {
                async pick() {
                    return next
                },
            },
        })
        try {
            assert.deepEqual(await open('choosePortrait', scope), {
                problem: 'Choose a PNG, JPEG, or WebP picture that can be read.',
            })
            next = null
            assert.equal(await open('choosePortrait', scope), null)
        } finally {
            await small.close()
        }
    } finally {
        await server.close()
    }
})

test('saving a chosen portrait uploads it, writes the file id, and rolls back a failed save', async () => {
    const state = { detail: detail() }
    const server = await pictureServer(state)
    const request = await signedIn(server, {
        files: {
            async pick() {
                return bytesHandle({ name: 'face.png', bytes: png, contentType: 'image/png', width: 1, height: 1 })
            },
        },
    })
    const scope = { account: user.email, space, bot }
    try {
        const chosen = await request('choosePortrait', scope)
        const saved = await request('definition', scope)
        state.failPut = true
        await assert.rejects(
            request('updateBot', {
                ...scope,
                saved: saved.saved,
                portrait: chosen.uri,
                previousFile: fileId,
            }),
        )
        assert.equal(state.uploads.length, 1)
        assert.equal(state.rollbacks, 1)
        assert.equal(state.writes, undefined)

        state.failPut = false
        const again = await request('choosePortrait', scope)
        const updated = await request('updateBot', {
            ...scope,
            saved: saved.saved,
            portrait: again.uri,
            previousFile: fileId,
        })
        assert.equal(updated.fileId, nextFile)
        assert.equal(state.uploads.length, 2)
        assert.deepEqual(state.uploads[1], Buffer.from(png))
        assert.equal(state.writes[0].avatar.fileId, nextFile)
        const posted = server.seen.find((call) => call.method === 'POST' && call.path.includes('/look/picture'))
        assert.equal(posted.path, `/api/spaces/${space}/bots/${bot}/look/picture?name=bot-picture.png`)
        assert.equal(posted.headers.authorization, 'Bearer access-1')
    } finally {
        await server.close()
    }
})

test('clearing a portrait sends a null file id and a stale previous file is refused', async () => {
    const state = { detail: detail() }
    const server = await pictureServer(state)
    const request = await signedIn(server)
    const scope = { account: user.email, space, bot }
    try {
        const saved = await request('definition', scope)
        const cleared = await request('updateBot', {
            ...scope,
            saved: saved.saved,
            symbol: '',
            previousFile: fileId,
        })
        assert.equal(cleared.fileId, undefined)
        assert.equal(state.writes[0].avatar.fileId, null)
        await assert.rejects(
            request('updateBot', { ...scope, saved: saved.saved, portrait: 'data:image/png;base64,AAAA', previousFile: fileId }),
            StaleDefinition,
        )
        await assert.rejects(
            request('updateBot', {
                ...scope,
                saved: cleared.saved,
                portrait: 'data:image/png;base64,AAAA',
            }),
            /Choose a picture first/,
        )
    } finally {
        await server.close()
    }
})

test('a missing host picker cannot choose a portrait', async () => {
    const server = await pictureServer()
    const request = await signedIn(server)
    try {
        await assert.rejects(request('choosePortrait', { account: user.email, space }), /Choose a file first/)
    } finally {
        await server.close()
    }
})
