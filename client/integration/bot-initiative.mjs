// Initiative and plan for the #1854 smoke: the shared actions for one person. The first write
// turns the level off, so the server schedules no check or brief for it, and nothing here asks a
// model for anything.
import { isDeepStrictEqual } from 'node:util'
import { createApiTransport } from '../src/actions.ts'
import { memoryStore } from '../src/session.ts'

const deviceZone = 'Europe/Oslo'
const savedZone = 'America/New_York'
const missingBot = '00000000-0000-4000-8000-000000000004'

const settingNames = [
    'level',
    'sources',
    'quietHours',
    'briefTime',
    'dailyBudget',
    'actAfterUntrusted',
    'mutedTopics',
    'kinds',
    'dreamApply',
    'changeFeeds',
]
const settingsOf = (value) => Object.fromEntries(settingNames.map((name) => [name, value[name]]))

export async function exerciseBotInitiative({ origin, account, bot, sibling, check, refuse, fetch: send = fetch }) {
    const request = createApiTransport({ mode: 'device', store: memoryStore(), fetch: (url, init) => send(url, init) })
    const person = await request('login', { address: origin, ...account })
    const scope = { account: person.account, space: person.spaces[0].id }
    const run = (action, args) => request(action, { ...scope, timeZone: deviceZone, ...args })
    const same = (actual, expected, step) => check(isDeepStrictEqual(actual, expected), step, true, false)
    const idle = (value, step) =>
        check(
            [value.nextCheckAt, value.nextBriefAt, value.lastPassAt, value.lastBriefAt].every((at) => at === null),
            `${step} scheduled nothing`,
            true,
            false,
        )

    // The first chat enrolled the person with the bot they wrote to, and that bot leads.
    const start = await run('botInitiative')
    check(start.lead?.botId === sibling, 'the bot of the first chat leads', true, false)
    check(start.pausedUntil === null, 'initiative starts unpaused', true, false)
    same(await run('botPlan'), [], 'plan starts empty')

    let expected = {
        level: 'off',
        sources: ['notes', 'conversations'],
        quietHours: { start: '22:30', end: '06:15', timeZone: savedZone },
        briefTime: '07:45',
        dailyBudget: { cost: 2.375, tokens: null },
        actAfterUntrusted: 'allow',
        mutedTopics: ['Sample 1854 muted topic'],
        kinds: { morningBrief: false, headsUp: true, readyDraft: false, morningOnly: false },
        dreamApply: 'auto',
        changeFeeds: [],
    }
    let plan = []
    let pausedUntil = null
    const holds = (value, step) => {
        same(settingsOf(value), expected, `${step} settings`)
        same(value.plan, plan, `${step} plan`)
        check(value.pausedUntil === pausedUntil, `${step} pause`, true, false)
        check(value.lead?.botId === sibling, `${step} lead`, true, false)
        idle(value, step)
    }
    const reads = async (step) => holds(await run('botInitiative'), step)
    const edit = async (changes, step) => {
        const quietHours = { ...expected.quietHours, ...changes.quietHours }
        const kinds = { ...expected.kinds, ...changes.kinds }
        expected = { ...expected, ...changes, quietHours, kinds }
        holds(await run('setBotInitiative', { changes }), step)
        await reads(`${step} reread`)
    }

    const { changeFeeds: noFeeds, ...first } = expected
    holds(await run('setBotInitiative', { changes: first }), 'saved initiative with a decimal budget')
    await reads('saved initiative reread')
    await edit({ quietHours: { end: '06:30' } }, 'quiet end edit')
    await edit({ kinds: { headsUp: false } }, 'kind edit')
    await edit({ dailyBudget: { cost: null, tokens: 150000 } }, 'token budget edit')
    await edit({ briefTime: '08:05' }, 'brief time edit')
    await refuse(
        run('setBotInitiative', { changes: { dailyBudget: { cost: 1.5, tokens: 10 } } }),
        'budget in both cost and tokens refused',
        { status: 400 },
    )
    await reads('refused budget')

    const add = async (entry) => {
        const added = await run('addBotPlanEntry', entry)
        same(
            added,
            { id: added.id, due: null, ...entry, source: 'person', sourceRef: null, updatedAt: added.updatedAt },
            `added ${entry.list} entry`,
        )
        return added
    }
    const planReads = async (step) => {
        same(await run('botPlan'), plan, step)
        await reads(step)
    }
    const goal = await add({ list: 'goals', text: 'Sample 1854 goal' })
    let entry = await add({ list: 'upcoming', text: 'Sample 1854 upcoming', due: '2026-12-22T09:00:00+01:00' })
    plan = [goal, entry]
    await planReads('populated plan')

    const change = async (changes, step) => {
        const changed = await run('changeBotPlanEntry', { entryId: entry.id, ...changes })
        same(changed, { ...entry, ...changes, updatedAt: changed.updatedAt }, step)
        entry = changed
        plan = [goal, entry]
        await planReads(`${step} reread`)
    }
    await change({ text: 'Sample 1854 upcoming edited' }, 'plan text edit keeps its list and due date')
    await change({ list: 'loops' }, 'plan move keeps its text and due date')
    await change({ due: null }, 'plan due date cleared')
    await change({ due: '2026-12-23T10:30:00+01:00' }, 'plan due date set again')

    const paused = await run('pauseBotInitiative', { paused: true })
    pausedUntil = paused.pausedUntil
    const ahead = Date.parse(pausedUntil) - Date.now()
    check(ahead > 0 && ahead <= 26 * 3600000, 'pause ends within a day', true, false)
    const clock = new Intl.DateTimeFormat('en-GB', { timeZone: savedZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    check(clock.format(new Date(pausedUntil)) === '00:00', 'pause ends at midnight in the saved zone', true, false)
    holds(paused, 'paused')
    await reads('paused reread')
    await edit({ briefTime: '09:15' }, 'edit while paused')

    pausedUntil = null
    holds(await run('pauseBotInitiative', { paused: false }), 'resumed')
    await reads('resumed reread')

    await refuse(run('removeBotPlanEntry', { entryId: entry.id }), 'unconfirmed plan removal refused')
    await planReads('unconfirmed removal kept the plan')
    await run('removeBotPlanEntry', { entryId: entry.id, confirmed: true })
    plan = [goal]
    await planReads('confirmed removal kept the other entry')
    await refuse(
        run('removeBotPlanEntry', { entryId: entry.id, confirmed: true }),
        'repeated plan removal refused',
        { status: 404 },
    )
    await refuse(run('changeBotPlanEntry', { entryId: entry.id, text: 'gone' }), 'removed entry edit refused', {
        status: 404,
    })
    await refuse(run('setInitiativeLead', { bot: missingBot }), 'missing bot refused as lead', { status: 404 })
    await refuse(run('setInitiativeLead', { bot }), 'paused bot refused as lead', { status: 400 })
    holds(await run('setInitiativeLead', { bot: sibling }), 'lead chosen again')
    await refuse(run('watchSource', { kind: 'mail', on: false }), 'mail that was never checked refused', { status: 404 })
    await reads('refused source')
    const task = await add({ list: 'loops', text: 'Sample 1854 open item' })
    const open = async () => (await run('leadActivity', { view: 'open' })).items.map(item => item.id)
    same(await open(), [task.id], 'activity shows only open items')
    await run('finishPlanEntry', { entryId: task.id, reviewed: task, confirmed: true })
    same(await open(), [], 'a completed item leaves activity')
    await planReads('marking done kept the goal')
    await request('logout')
}
