import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { exerciseBotInitiative } from '../integration/bot-initiative.mjs'
import { botInitiativeActions } from '../src/botInitiativeHandlers.ts'

const origin = 'http://127.0.0.1:49998'
const space = '99999999-9999-4999-8999-999999999999'
const bot = '33333333-3333-4333-8333-333333333333'
const sibling = '44444444-4444-4444-8444-444444444444'
const account = { email: 'sample.1854@example.test', password: 'sample-password' }

const problem = (status) => Response.json({ status, title: 'Sample refusal' }, { status })

// The next local midnight, found a quarter hour at a time so the zone's own rules apply.
function midnight(timeZone) {
    const clock = new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    let at = Math.ceil(Date.now() / 900000) * 900000
    while (clock.format(at) !== '00:00') at += 900000
    return new Date(at).toISOString()
}

// Runs the live phase against an in-memory server. `fault` breaks one server behaviour.
async function exercise(fault) {
    const state = { settings: null, plan: [], lead: sibling }
    const seen = []
    let ids = 0
    const defaults = (zone) => ({
        botAllowed: true,
        deploymentAllowed: true,
        level: 'draft',
        sources: ['conversations', 'notes', 'tool_reads'],
        quietHours: { start: '21:00', end: '07:00', timeZone: zone },
        briefTime: '08:00',
        dailyBudget: { cost: 5, tokens: null },
        budgetSpent: false,
        spend: { cost: 0, currency: 'USD', inputTokens: 0, outputTokens: 0, hasUnpricedCalls: false },
        actAfterUntrusted: 'ask',
        mutedTopics: [],
        kinds: { morningBrief: true, headsUp: true, readyDraft: true },
        dreamApply: 'review',
        changeFeeds: [],
        pausedUntil: null,
        nextCheckAt: null,
        nextBriefAt: null,
        lastPassAt: null,
        lastBriefAt: null,
        lastBriefSent: null,
    })
    await exerciseBotInitiative({
        origin,
        account,
        bot,
        sibling,
        check: (ok, step) => assert.ok(ok, step),
        refuse: (promise, step, { status } = {}) =>
            assert.rejects(promise, status === undefined ? Error : { status }, step),
        async fetch(url, init) {
            const { pathname, searchParams } = new URL(url)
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
                return Response.json({ accessToken: 'access', refreshToken: 'refresh', expiresIn: 600 })
            }
            if (pathname === '/api/sign-out') return new Response(null, { status: 204 })
            const [, area, rest] = pathname.match(/\/me\/(initiative|plan)(?:\/([^/]+))?(?:\/done)?$/) ?? []
            if (!area) return problem(404)
            const body = init.body ? JSON.parse(init.body) : undefined
            const answer = () =>
                Response.json({
                    ...(state.settings ?? defaults(searchParams.get('zone') ?? 'UTC')),
                    lead: { botId: state.lead, name: 'Sample lead' },
                    plan: state.plan,
                })
            if (area === 'initiative') {
                if (rest === 'activity') {
                    return Response.json({ items: state.plan.filter(entry => entry.list === 'loops').map(entry => ({
                        id: entry.id, kind: 'promise', title: entry.text, due: entry.due, state: 'open',
                        nextCheckAt: null, noticedBy: null, sources: [],
                    })), activity: [] })
                }
                if (rest === 'lead') {
                    if (body.botId === bot) return problem(400)
                    if (body.botId !== sibling) return problem(404)
                    if (fault === 'lead-resets') state.settings = null
                } else if (rest === 'pause') {
                    const current = state.settings ?? defaults(body.timeZone)
                    const zone = fault === 'device-midnight' ? body.timeZone : current.quietHours.timeZone
                    state.settings = { ...current, pausedUntil: body.paused ? midnight(zone) : null }
                    if (fault === 'pause-schedules') state.settings.nextCheckAt = new Date().toISOString()
                } else if (init.method === 'PUT') {
                    if (body.dailyBudget.cost !== null && body.dailyBudget.tokens !== null) return problem(400)
                    const current = state.settings ?? defaults(body.quietHours.timeZone)
                    state.settings = { ...current, ...body, changeFeeds: [] }
                    if (fault === 'save-resumes') state.settings.pausedUntil = null
                    if (fault === 'save-drops-budget') state.settings.dailyBudget = { cost: null, tokens: null }
                }
                return answer()
            }
            if (init.method === 'GET') return Response.json(state.plan)
            const index = state.plan.findIndex((entry) => entry.id === rest)
            if (init.method === 'DELETE' || (init.method === 'POST' && pathname.endsWith('/done'))) {
                if (index < 0) return problem(404)
                if (fault !== 'remove-ignored') state.plan.splice(index, 1)
                return new Response(null, { status: 204 })
            }
            const old = state.plan[index]
            const { clearDue, due, ...fields } = body
            const entry = {
                id: old?.id ?? `00000000-0000-4000-8000-${String(++ids + 100).padStart(12, '0')}`,
                ...fields,
                due: clearDue ? null : (due ?? (fault === 'edit-drops-due' ? null : (old?.due ?? null))),
                source: 'person',
                sourceRef: null,
                updatedAt: new Date().toISOString(),
            }
            if (old) state.plan.splice(index, 1)
            state.plan.push(entry)
            const order = ['goals', 'upcoming', 'loops', 'ideas']
            state.plan.sort((left, right) => order.indexOf(left.list) - order.indexOf(right.list))
            return Response.json(entry, { status: old ? 200 : 201 })
        },
    })
    return seen
}

test('the initiative phase uses only sign-in and the person’s own initiative and plan routes', async () => {
    const seen = await exercise()
    const routes = seen.filter((route) => !/\/api\/(antiforgery|sign-in|sign-out|native\/session)$/.test(route))
    assert.ok(routes.every((route) => /\/me\/(initiative(\/(pause|lead|activity|watched\/mail))?|plan(\/[^/]+(\/done)?)?)$/.test(route)))
})

for (const [fault, failure] of [
    ['save-drops-budget', /saved initiative with a decimal budget settings/],
    ['save-resumes', /edit while paused pause/],
    ['device-midnight', /pause ends at midnight in the saved zone/],
    ['pause-schedules', /paused scheduled nothing/],
    ['edit-drops-due', /plan text edit keeps its list and due date/],
    ['remove-ignored', /confirmed removal kept the other entry/],
    ['lead-resets', /lead chosen again settings/],
]) {
    test(`the initiative phase fails on a server with the ${fault} fault`, async () => {
        await assert.rejects(exercise(fault), failure)
    })
}

test('the smoke runs all initiative actions beside the paused imported copy', () => {
    const phase = fs.readFileSync(new URL('../integration/bot-initiative.mjs', import.meta.url), 'utf8')
    for (const action of botInitiativeActions) assert.match(phase, new RegExp(`'${action}'`))
    assert.match(phase, /level: 'off'/)
    const smoke = fs.readFileSync(new URL('../integration/run.mjs', import.meta.url), 'utf8')
    assert.match(smoke, /bot: copy\.id,\s+sibling: bot\.id,/)
})
