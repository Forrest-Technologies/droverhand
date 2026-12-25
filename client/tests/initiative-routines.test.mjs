import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { entryBody, entryDraft, settingsBody, settingsDraft } from '../src/initiativeDraft.ts'
import { initiativeBodyOf, readBotInitiative } from '../src/botInitiative.ts'
import { handleBotInitiative } from '../src/botInitiativeHandlers.ts'
import { handleBotRoutines } from '../src/botRoutinesHandlers.ts'
import { routineGroups } from '../src/routineGroups.ts'

const bot = randomUUID()
const feed = randomUUID()
const entry = {
    id: randomUUID(),
    list: 'ideas',
    text: 'Sample proposal',
    due: '2026-12-20T05:10:31.123Z',
    source: 'person',
    sourceRef: null,
    updatedAt: '2026-12-19T17:00:12Z',
}
const wire = {
    botAllowed: false,
    deploymentAllowed: true,
    level: 'off',
    sources: ['notes'],
    quietHours: { start: '22:00', end: '06:00', timeZone: 'Asia/Tokyo' },
    briefTime: '07:30',
    dailyBudget: { cost: '1.25' },
    budgetSpent: false,
    spend: { cost: 0, currency: 'USD', inputTokens: 0, outputTokens: 0, hasUnpricedCalls: false },
    actAfterUntrusted: 'ask',
    mutedTopics: ['Sample topic'],
    kinds: { morningBrief: true, headsUp: false, readyDraft: false },
    dreamApply: 'review',
    plan: [entry],
    changeFeeds: [{ toolId: feed, name: '', connection: '', selected: true }],
}
const settings = readBotInitiative(wire)

test('personal settings round trip while the bot is off and keep just one budget unit', () => {
    const draft = settingsDraft(settings)
    assert.deepEqual(settingsBody(draft), initiativeBodyOf(settings, {}))
    const body = settingsBody({ ...draft, unit: 'tokens', amount: '1200', topics: 'One\n\n Two ' })
    assert.deepEqual(body.dailyBudget, { cost: null, tokens: 1200 })
    assert.deepEqual(body.mutedTopics, ['One', 'Two'])
    assert.deepEqual(body.changeFeeds, [feed])
    assert.deepEqual(settingsBody({ ...draft, unit: 'none' }).dailyBudget, { cost: null, tokens: null })
    for (const amount of ['0', '-2', '0.2', '1e9', '9007199254740992', '']) {
        assert.throws(() => settingsBody({ ...draft, unit: 'tokens', amount }), /whole number/)
    }
    assert.throws(() => settingsBody({ ...draft, sources: [] }), /source/)
    assert.throws(() => settingsBody({ ...draft, briefTime: '24:00' }), /hours and minutes/)
    assert.throws(
        () => settingsBody({ ...draft, quietHours: { ...draft.quietHours, end: '8' } }),
        /hours and minutes/,
    )
})

test('plan edits distinguish a cleared deadline from an untouched instant and refuse rollover dates', () => {
    const draft = entryDraft(entry)
    assert.deepEqual(entryBody({ ...draft, list: 'goals' }, entry), { list: 'goals', text: entry.text })
    assert.equal(entryBody({ ...draft, due: '' }, entry).due, null)
    assert.equal(
        entryBody({ ...draft, due: '2027-02-01 10:15' }).due,
        new Date(2027, 1, 1, 10, 15).toISOString(),
    )
    assert.throws(() => entryBody({ ...draft, due: '2027-02-29 10:15' }), /valid local/)
    assert.throws(() => entryBody({ ...draft, text: ' ' }), /Write/)
})

test('a newly selected feed or changed plan entry invalidates the reviewed draft before any write', async () => {
    const http = {
        spaceId: randomUUID(),
        async request(method, path) {
            assert.equal(method, 'GET')
            const value = path.endsWith('/plan')
                ? [{ ...entry, text: 'Changed elsewhere' }]
                : {
                      ...wire,
                      changeFeeds: [
                          ...wire.changeFeeds,
                          { ...wire.changeFeeds[0], toolId: randomUUID() },
                      ],
                  }
            return { value, status: 200 }
        },
    }
    await assert.rejects(
        handleBotInitiative(http, 'setBotInitiative', {
            bot,
            timeZone: 'UTC',
            changes: { changeFeeds: [] },
            confirmed: true,
            reviewed: initiativeBodyOf(settings, {}),
        }),
        { status: 409 },
    )
    for (const action of ['changeBotPlanEntry', 'removeBotPlanEntry']) {
        await assert.rejects(
            handleBotInitiative(http, action, {
                bot,
                entryId: entry.id,
                text: 'Sample edit',
                reviewed: entry,
                confirmed: true,
            }),
            { status: 409 },
        )
    }
})

test('mine rechecks the reviewed routine without an admin read and refuses changes or missing rows', async () => {
    const reviewed = {
        id: randomUUID(),
        botId: bot,
        ownerUserId: randomUUID(),
        cron: '0 8 * * *',
        timeZone: 'UTC',
        prompt: 'Sample check',
        threadMode: 'same_thread',
        enabled: true,
        nextRunAt: null,
        trigger: 'time',
    }
    for (const value of [
        [],
        [{ ...reviewed, enabled: false }],
        [{ ...reviewed, prompt: 'Changed elsewhere' }],
    ]) {
        const http = {
            spaceId: randomUUID(),
            async request(method, path) {
                assert.equal(method, 'GET')
                assert.equal(path, '/api/spaces/' + http.spaceId + '/schedules/mine')
                return { status: 200, value }
            },
        }
        await assert.rejects(handleBotRoutines(http, 'turnOffMyRoutine', { routine: reviewed.id, reviewed }), {
            status: 409,
        })
    }
})

test('routines group by the next local day across pages, with unscheduled, incoming and off kept separate', () => {
    const timed = nextRunAt => ({ enabled: true, trigger: 'time', nextRunAt })
    const a = timed('2027-01-01T23:00:00Z')
    const b = timed('2027-01-02T02:00:00Z')
    const c = timed('2027-01-02T09:00:00Z')
    const call = { ...timed(null), trigger: 'call' }
    const off = { ...call, enabled: false }
    const { groups, off: disabled } = routineGroups([c, call, b, off, timed(null), a], 'America/New_York')
    assert.deepEqual([...groups.values()], [[a, b], [c], [timed(null)], [call]])
    assert.deepEqual(disabled, [off])
})
