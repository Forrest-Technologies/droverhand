import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { createApiTransport } from '../src/actions.ts'
import { memoryStore, refreshKey } from '../src/session.ts'

const server = 'https://sample.example.test'
const email = 'sample@example.test'
const displayName = 'Sample account'
const signed = {
    userId: randomUUID(), email, displayName,
    spaces: ['first', 'second'].map(id => ({ id, kind: 'team', name: id, slug: id, role: 'member' })),
}
const scope = { account: email, space: 'first' }
const password = ' ' + randomUUID() + ' '
const newPassword = randomUUID()
const code = randomUUID()
const register = { server, email, displayName, password, acceptedTermsVersion: null }
const reset = { server, email, code, newPassword }
const change = { ...scope, currentPassword: password, newPassword }
const reply = (status, data, cookies = []) => {
    const headers = new Headers({ 'Content-Type': 'application/json' })
    for (const cookie of cookies) headers.append('Set-Cookie', cookie + '; Path=/; Secure')
    return new Response(JSON.stringify(data), { status, headers })
}

function sample(mode, answer, store = memoryStore()) {
    const seen = []
    const proof = randomUUID()
    const request = createApiTransport({
        mode, pageOrigin: server, store,
        readAntiforgery: mode === 'browser' ? () => proof : undefined,
        async fetch(url, init) {
            const path = new URL(url).pathname
            seen.push({ url, path, ...init })
            if (path === '/api/antiforgery') return reply(204, undefined, ['XSRF-TOKEN=' + proof])
            return answer(path, init, proof)
        },
    })
    return { request, seen, store }
}

function safe(value) {
    for (const secret of [password.trim(), code, newPassword]) assert.ok(!String(value).includes(secret))
}

test('registration availability reads a valid v1 policy without binding or remembering the server', async () => {
    let response = reply(404)
    const { request, seen } = sample('device', () => response)
    const status = () => request('registrationStatus', { server })
    assert.equal(await status(), null)
    for (const termsVersion of [null, 'Sample-2026']) {
        response = reply(200, { termsVersion, ignored: code })
        assert.deepEqual(await status(), { termsVersion, requiresEmailCode: false })
        response = reply(200, { termsVersion, requiresEmailCode: true })
        assert.deepEqual(await status(), { termsVersion, requiresEmailCode: true })
    }
    for (const body of [
        null, {}, { termsVersion: false }, { termsVersion: ' ' }, { termsVersion: 'x'.repeat(65) },
        { termsVersion: null, requiresEmailCode: 'false' },
    ]) {
        response = reply(200, body)
        await assert.rejects(status(), /check registration/)
    }
    assert.equal(await request('address'), null)
    assert.ok(seen.every(r => r.path === '/api/register' && r.method === 'GET' && !r.body && r.credentials === 'omit'))
})

test('foreign browser origins, short passwords and invalid or stale scopes fail before sending credentials', async () => {
    const { request, seen } = sample('browser', () => reply(201, signed))
    for (const [action, args] of [
        ['registrationStatus', {}], ['register', register], ['requestPasswordReset', reset], ['resetPassword', reset],
    ]) {
        await assert.rejects(request(action, { ...args, server: 'https://other.example.test' }))
    }
    await assert.rejects(request('register', { ...register, password: password.slice(0, 11) }))
    await assert.rejects(request('register', { ...register, acceptedTermsVersion: false }))
    await assert.rejects(request('resetPassword', { ...reset, code: ' ' }))
    await assert.rejects(request('changePassword', change))
    assert.equal(seen.length, 0)
    await request('register', register)
    await assert.rejects(request('requestPasswordReset', reset))
    await assert.rejects(request('resetPassword', reset))
    await assert.rejects(request('register', register))
    await assert.rejects(request('changePassword', { ...change, account: 'other@example.test' }))
    await assert.rejects(request('changePassword', { ...change, space: 'unknown' }))
    await assert.rejects(request('changePassword', { ...change, newPassword: '' }))
    await assert.rejects(request('changePassword', { ...change, space: 'second' }))
    assert.equal(seen.length, 2)
})

test('browser registration sends the accepted version and password exactly once, then changes with the signed-in scope', async () => {
    const terms = 'Sample 42'
    const { request, seen } = sample('browser', path => path === '/api/register' ? reply(201, signed) : reply(204))
    assert.equal((await request('register', { ...register, acceptedTermsVersion: terms, code })).account, email)
    await request('changePassword', { ...change, code })
    const posts = seen.filter(r => r.method === 'POST')
    assert.deepEqual(posts.map(r => r.path), ['/api/register', '/api/account/password'])
    for (const r of posts) {
        assert.equal(r.credentials, 'include')
        assert.ok(r.headers.has('X-XSRF-TOKEN') && !r.headers.has('Authorization'))
        assert.equal(r.redirect, 'manual')
        safe(r.url)
    }
    const body = JSON.parse(posts[0].body)
    assert.deepEqual(Object.keys(body).sort(), ['acceptedTermsVersion', 'displayName', 'email', 'password'])
    assert.ok(body.password === password && body.acceptedTermsVersion === terms)
    const changed = JSON.parse(posts[1].body)
    assert.deepEqual(Object.keys(changed).sort(), ['currentPassword', 'newPassword'])
    assert.ok(changed.currentPassword === password && changed.newPassword === newPassword)
})

test('verified registration requests a code before submitting it with the account details', async () => {
    const { request, seen } = sample('browser', path => path === '/api/register/start' ? reply(202) : reply(201, signed))
    await request('startRegistration', { ...register, code })
    await assert.rejects(request('register', { ...register, verificationCode: ' ' }))
    await request('register', { ...register, verificationCode: ' ' + code + ' ' })
    const posts = seen.filter(r => r.method === 'POST')
    assert.deepEqual(posts.map(r => r.path), ['/api/register/start', '/api/register'])
    assert.deepEqual(JSON.parse(posts[0].body), { email })
    assert.ok(JSON.parse(posts[1].body).verificationCode === code)
    for (const post of posts) {
        assert.ok(post.headers.has('X-XSRF-TOKEN') && !post.headers.has('Authorization'))
        safe(post.url)
    }
})

test('requesting a reset code sends only the email and a request token without signing in', async () => {
    for (const mode of ['browser', 'device']) {
        const { request, seen } = sample(mode, () => reply(202))
        await assert.rejects(request('requestPasswordReset', { server, email: ' ' }))
        assert.equal(seen.length, 0)
        await request('requestPasswordReset', { ...reset, email: ' ' + email + ' ' })
        const posts = seen.filter(r => r.method === 'POST')
        assert.deepEqual(posts.map(r => r.path), ['/api/password-reset/request'])
        assert.deepEqual(JSON.parse(posts[0].body), { email })
        assert.ok(posts[0].headers.has('X-XSRF-TOKEN') && !posts[0].headers.has('Authorization'))
        assert.equal(posts[0].redirect, 'manual')
    }
})

test('reset trims the code without folding case and signs in once only after a confirmed reset', async () => {
    for (const login of [200, 401]) {
        const { request, seen } = sample('browser', path => path === '/api/password-reset' ? reply(204) : reply(login, signed))
        const result = await request('resetPassword', { ...reset, code: ' ' + code + ' ', password })
        if (login === 401) assert.equal(result, null)
        else assert.equal(result.account, email)
        const posts = seen.filter(r => r.method === 'POST')
        assert.deepEqual(posts.map(r => r.path), ['/api/password-reset', '/api/sign-in'])
        const body = JSON.parse(posts[0].body)
        assert.deepEqual(Object.keys(body).sort(), ['code', 'email', 'newPassword'])
        assert.ok(body.code === code && body.newPassword === newPassword)
        assert.ok(JSON.parse(posts[1].body).password === newPassword)
        for (const r of posts) {
            assert.ok(r.headers.has('X-XSRF-TOKEN'))
            safe(r.url)
        }
    }
})

test('account errors discard echoed credentials and conflict bodies, never retrying a failed write', async () => {
    const echo = { title: password, refusal: code, secret: newPassword }
    for (const status of [400, 401, 404, 409, 429, 501, 503, 200]) {
        for (const [action, args] of [
            ['startRegistration', register], ['register', register], ['requestPasswordReset', reset],
            ['resetPassword', reset], ['changePassword', change],
        ]) {
            const { request, seen } = sample('browser', path =>
                path === '/api/sign-in' ? reply(200, signed) : reply(status, echo))
            if (action === 'changePassword') await request('login', { address: server, email, password })
            const start = seen.length
            await assert.rejects(request(action, args), error => {
                safe(error.message)
                safe(JSON.stringify(error))
                if (status !== 200) assert.equal(error.status, status)
                return true
            })
            assert.equal(seen.slice(start).filter(r => r.method === 'POST').length, 1)
        }
    }
})

test('native password change exchanges renewed cookies and restores using only the rotated refresh ticket', async () => {
    const store = memoryStore()
    const saved = []
    const recording = { ...store, set: (key, value) => { saved.push([key, value]); return store.set(key, value) } }
    const tickets = Array.from({ length: 3 }, () => ({ accessToken: randomUUID(), refreshToken: randomUUID(), expiresIn: 600 }))
    const cookies = [randomUUID(), randomUUID()]
    let exchanges = 0
    const answer = path => {
        if (path === '/api/native/session') return reply(200, tickets[exchanges++])
        if (path === '/api/native/refresh') return reply(200, tickets[2])
        if (path === '/api/session') return reply(200, signed)
        const registration = path === '/api/register'
        return reply(registration ? 201 : 204, registration ? signed : undefined,
            ['__Host-Drover.Session=' + cookies[registration ? 0 : 1], 'XSRF-TOKEN=' + randomUUID()])
    }
    const { request, seen } = sample('device', answer, recording)
    await request('register', register)
    assert.deepEqual(await request('changePassword', change), { sessionOnly: false })
    const post = seen.find(r => r.path === '/api/account/password')
    assert.ok(post.headers.get('Authorization') === 'Bearer ' + tickets[0].accessToken)
    assert.ok(!post.headers.has('cookie') && !post.headers.has('x-xsrf-token'))
    const exchangesSent = seen.filter(r => r.path === '/api/native/session')
    assert.equal(exchangesSent.length, 2)
    for (const [i, item] of exchangesSent.entries()) {
        assert.ok(item.headers.get('Cookie').includes(cookies[i]))
        assert.ok(item.headers.has('X-XSRF-TOKEN') && !item.headers.has('Authorization'))
    }
    assert.ok(await store.get(refreshKey(server)) === tickets[1].refreshToken)
    const restarted = sample('device', answer, recording)
    assert.equal((await restarted.request('resume', { address: server })).account, email)
    assert.ok(JSON.parse(restarted.seen[0].body).refreshToken === tickets[1].refreshToken)
    safe(JSON.stringify(saved))
})

test('an old password form cannot sign out a replacement session when its response arrives late', async () => {
    const pending = Promise.withResolvers()
    const sent = Promise.withResolvers()
    const { request } = sample('browser', path => {
        if (path === '/api/account/password') {
            sent.resolve()
            return pending.promise
        }
        if (path === '/api/sign-out') return reply(204)
        return reply(200, signed)
    })
    await request('login', { address: server, email, password })
    const changing = request('changePassword', change)
    await sent.promise
    await request('logout')
    await request('login', { address: server, email, password })
    pending.resolve(reply(401))
    await assert.rejects(changing, error => error.status !== 401)
})

test('a server change during an antiforgery check prevents registration and reset submissions', async () => {
    for (const [action, args] of [['register', register], ['requestPasswordReset', reset], ['resetPassword', reset]]) {
        const pending = Promise.withResolvers()
        const sent = []
        const request = createApiTransport({
            mode: 'device', store: memoryStore(),
            async fetch(url, init) {
                sent.push(init.method)
                if (url.endsWith('/api/antiforgery')) return pending.promise
                return reply(401)
            },
        })
        const result = request(action, args)
        await request('resume', { address: 'https://other.example.test' })
        pending.resolve(reply(204, undefined, ['XSRF-TOKEN=' + randomUUID()]))
        await assert.rejects(result)
        assert.deepEqual(sent, ['GET', 'GET'])
    }
})

test('an unavailable native exchange keeps the renewed cookie in memory and drops the old refresh ticket', async () => {
    const ticket = { accessToken: randomUUID(), refreshToken: randomUUID(), expiresIn: 600 }
    const renewed = randomUUID()
    let exchanges = 0
    const { request, store, seen } = sample('device', path => {
        if (path === '/api/native/session') return ++exchanges === 1 ? reply(200, ticket) : reply(503)
        if (path === '/api/register') return reply(201, signed, ['__Host-Drover.Session=' + randomUUID()])
        if (path === '/api/account/password') return reply(204, undefined,
            ['__Host-Drover.Session=' + renewed, 'XSRF-TOKEN=' + randomUUID()])
        return reply(200, [])
    })
    await request('register', register)
    assert.deepEqual(await request('changePassword', change), { sessionOnly: true })
    assert.equal(await store.get(refreshKey(server)), null)
    await request('bots', scope)
    assert.ok(seen.at(-1).headers.get('cookie').includes(renewed))
    assert.equal(exchanges, 2)
})
