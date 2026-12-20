import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { exerciseBotNotify } from '../integration/bot-notify.mjs'

const origin = 'http://127.0.0.1:49998'
const space = '99999999-9999-4999-8999-999999999999'
const bot = '33333333-3333-4333-8333-333333333333'
const sibling = '44444444-4444-4444-8444-444444444444'
const account = { email: 'sample.1854@example.test', password: 'sample-password' }

// Runs the live phase against an in-memory server. `key` decides what a stored mute belongs to.
async function exercise(key) {
    const muted = new Set()
    const seen = []
    let sessions = 0
    await exerciseBotNotify({
        origin,
        account,
        bot,
        sibling,
        check: (ok, step) => assert.ok(ok, step),
        refuse: (promise, step, { status }) => assert.rejects(promise, { status }, step),
        async fetch(url, init) {
            const { pathname } = new URL(url)
            seen.push(`${init.method} ${pathname}`)
            if (pathname === '/api/antiforgery') {
                return new Response(null, { status: 204, headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            }
            if (pathname === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: account.email,
                    displayName: 'Sample 1854',
                    spaces: [{ id: space, name: 'Sample', slug: 'sample', kind: 'personal', role: 'owner' }],
                })
            }
            if (pathname === '/api/native/session') {
                sessions += 1
                return Response.json({ accessToken: `access-${sessions}`, refreshToken: `refresh-${sessions}`, expiresIn: 600 })
            }
            if (pathname === '/api/sign-out') return new Response(null, { status: 204 })
            const id = [bot, sibling].find((item) => pathname === `/api/spaces/${space}/bots/${item}/notify`)
            if (!id) return Response.json({ status: 404 }, { status: 404 })
            const stored = key(id, new Headers(init.headers).get('authorization'))
            if (init.method === 'PUT') {
                if (JSON.parse(init.body).notifies) muted.delete(stored)
                else muted.add(stored)
            }
            return Response.json({ notifies: !muted.has(stored) })
        },
    })
    return { seen, sessions }
}

test('the notification phase signs in twice and asks only for sign-in and notify routes', async () => {
    const { seen, sessions } = await exercise((id) => id)
    assert.equal(sessions, 2)
    const routes = seen.filter((route) => !/\/api\/(antiforgery|sign-in|sign-out|native\/session)$/.test(route))
    assert.ok(routes.length > 0)
    assert.ok(routes.every((route) => /^(GET|PUT) \/api\/spaces\/[^/]+\/bots\/[^/]+\/notify$/.test(route)))
})

test('the notification phase fails when a mute leaks to the sibling bot', async () => {
    await assert.rejects(exercise(() => 'every bot'), /mute left the sibling bot on/)
})

test('the notification phase fails when a mute stays in the session that made it', async () => {
    await assert.rejects(exercise((id, session) => `${session} ${id}`), /second session reads the mute/)
})

test('the smoke runs the notification phase after the computers phase with the imported copy as the sibling', () => {
    const smoke = fs.readFileSync(new URL('../integration/run.mjs', import.meta.url), 'utf8')
    assert.ok(smoke.indexOf('await exerciseBotNotify(') > smoke.indexOf('await exerciseConnectors('))
    assert.match(smoke, /bot: bot\.id,\s+sibling: copy\.id,/)
})
