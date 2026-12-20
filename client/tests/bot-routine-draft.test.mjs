import test from 'node:test'
import assert from 'node:assert/strict'
import { RoutineProblem, readRoutine, withoutSecret } from '../src/botRoutines.ts'
import { handleBotRoutines } from '../src/botRoutinesHandlers.ts'
import {
    askReplaceSecret,
    backToSecret,
    cancelAuthoring,
    cancelReplace,
    changeDraft,
    closeSecret,
    confirmDiscard,
    draftDirty,
    emptyAuthoring,
    emptySecret,
    gateOf,
    holdReveal,
    howToCall,
    keepEditing,
    leaveSecret,
    listedRow,
    markSecretCopied,
    openAuthoring,
    projectDraft,
    projectRow,
    saveArgs,
    saveWrite,
    startCreate,
    startEdit,
    switchAuthoring,
    takeReveal,
    turnOffWrite,
} from '../src/routineDraft.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    routine: '21212121-2121-4121-8121-212121212121',
    callRoutine: '23232323-2323-4232-8232-232323232323',
    owner: '31313131-3131-4131-8131-313131313131',
    other: '32323232-3232-4232-8232-323232323232',
    space: '99999999-9999-4999-8999-999999999999',
}

const onceSecret = 'call-secret-shown-once-never-again'
const origin = 'https://example.com'

const owner = { userId: ids.owner, role: 'owner' }
const admin = { userId: ids.other, role: 'admin' }
const member = { userId: ids.other, role: 'member' }

function timeRoutine(overrides = {}) {
    return readRoutine(
        {
            id: ids.routine,
            botId: ids.bot,
            ownerUserId: ids.owner,
            cron: '0 8 * * 1-5',
            timeZone: 'Europe/Berlin',
            prompt: 'Review overnight mail.',
            threadMode: 'same_thread',
            enabled: true,
            nextRunAt: '2026-12-21T07:00:00Z',
            trigger: 'time',
            ...overrides,
        },
        false,
    )
}

function callRoutine(overrides = {}) {
    return readRoutine(
        {
            id: ids.callRoutine,
            botId: ids.bot,
            ownerUserId: ids.owner,
            cron: '',
            timeZone: '',
            prompt: 'Handle the inbound event.',
            threadMode: 'same_thread',
            enabled: false,
            nextRunAt: null,
            trigger: 'call',
            callPath: '/api/calls/abc123',
            acceptingCalls: true,
            callsToday: 2,
            callsRefusedToday: 1,
            maxCallsPerDay: 20,
            callsADayCap: 100,
            callAuth: { preset: 'standard_webhooks', signatureHeader: 'webhook-signature' },
            eventFilter: { kinds: ['push'], repositories: ['sample/repo'] },
            ...overrides,
        },
        Boolean(overrides.callSecret),
    )
}

function options(overrides = {}) {
    return { allowCalls: true, maxCallBodyBytes: 16384, maxCallsPerHour: 30, callsADayCap: 100, ...overrides }
}

function holdsSecret(value) {
    return JSON.stringify(value).includes(onceSecret)
}

test('a new routine starts off, and a call create stays off even if the caller asks for on', async () => {
    const draft = startCreate(owner, 'UTC')
    assert.equal(draft.enabled, false)
    assert.equal(draftDirty(draft), false)
    const projection = projectDraft(draft, owner, options(), origin)
    assert.equal(projection.creating, true)
    assert.equal(projection.savesOn, false)
    assert.equal(projection.savedOffShown, true)
    assert.equal(projection.problem, 'Write what to ask the bot.')
    const filled = changeDraft(draft, { prompt: 'Handle the inbound event.', trigger: 'call' })
    const write = saveWrite(filled, options())
    assert.equal(write.enabled, false)
    assert.equal(write.trigger, 'call')
    assert.equal(write.cron, null)
    assert.equal('callAuth' in write, false)
    const args = saveArgs(filled, ids.bot, options())
    assert.equal(args.enabled, false)
    assert.equal('routine' in args, false)

    const posts = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            if (path.endsWith('/schedules/options')) return { status: 200, value: options() }
            if (method === 'POST') {
                posts.push(body)
                return { status: 201, value: { ...callRoutine(), enabled: false, callSecret: onceSecret } }
            }
            throw new Error(`unexpected ${method} ${path}`)
        },
    }
    const created = await handleBotRoutines(http, 'createRoutine', {
        bot: ids.bot,
        prompt: 'Handle the inbound event.',
        trigger: 'call',
        enabled: true,
    })
    assert.equal(posts[0].enabled, false)
    assert.equal(created.callSecret, onceSecret)
})

test('editing a call routine keeps advanced settings unless they change', () => {
    const saved = callRoutine()
    const draft = startEdit(saved, owner)
    assert.equal(draftDirty(draft), false)
    assert.deepEqual(draft.fields.callAuth, saved.callAuth)
    assert.deepEqual(draft.fields.eventFilter, saved.eventFilter)
    assert.equal(draft.fields.maxCallsPerDay, 20)
    const edited = changeDraft(draft, { prompt: 'Handle the inbound event now.' })
    const write = saveWrite(edited, options())
    assert.equal(write.prompt, 'Handle the inbound event now.')
    assert.equal(write.enabled, false)
    assert.equal(write.trigger, 'call')
    assert.equal('callAuth' in write, false)
    assert.equal('eventFilter' in write, false)
    assert.equal('maxCallsPerDay' in write, false)
    const capped = changeDraft(edited, { maxCallsPerDay: 10 })
    assert.equal(saveWrite(capped, options()).maxCallsPerDay, 10)
    const cleared = changeDraft(edited, { clearMaxCallsPerDay: true, maxCallsPerDay: null })
    assert.equal(saveWrite(cleared, options()).clearMaxCallsPerDay, true)
    const off = turnOffWrite(saved)
    assert.equal(off.enabled, false)
    assert.equal(off.trigger, 'call')
    assert.equal('callAuth' in off, false)
})

test('policy and owner gates match the server: members read, admins turn off, owners rewrite', () => {
    const saved = callRoutine({ enabled: true })
    const ownerGate = gateOf(owner, saved, options())
    assert.equal(ownerGate.canRewrite, true)
    assert.equal(ownerGate.canTurnOn, false)
    assert.equal(ownerGate.canReplaceSecret, true)
    const adminGate = gateOf(admin, saved, options())
    assert.equal(adminGate.canChange, true)
    assert.equal(adminGate.canRewrite, false)
    assert.equal(adminGate.canTurnOff, true)
    assert.equal(adminGate.canTurnOn, false)
    assert.equal(adminGate.canReplaceSecret, false)
    assert.equal(gateOf(owner, saved).canReplaceSecret, false)
    assert.equal(gateOf({ ...owner, role: 'admin' }, saved, options()).canReplaceSecret, true)
    assert.equal(adminGate.onlyTheMaker, 'Only the creator can edit the prompt or schedule.')
    const memberGate = gateOf(member, saved, options())
    assert.equal(memberGate.canChange, false)
    assert.equal(memberGate.canReplaceSecret, false)
    assert.throws(() => startCreate(member), (error) => error instanceof RoutineProblem)
    assert.throws(() => startEdit(saved, admin), /Only the creator/)
    assert.throws(() => startEdit(saved, member), /Owners and admins/)
    const off = options({ allowCalls: false })
    const draft = changeDraft(startCreate(owner, 'UTC'), { prompt: 'Handle the inbound event.', trigger: 'call' })
    const projection = projectDraft(draft, owner, off, origin)
    assert.equal(projection.callsOffWords, 'Routines started by a call are turned off on this server.')
    assert.throws(() => saveWrite(draft, off), /turned off/)
    assert.equal(gateOf(owner, saved, off).canReplaceSecret, false)
    const row = projectRow(saved, owner, options(), origin)
    assert.equal(row.address, 'https://example.com/api/calls/abc123')
    assert.equal(row.call.howToCall.includes('$DROVER_ROUTINE_SECRET'), true)
    assert.equal(holdsSecret(row), false)
    assert.equal(projectRow(saved, member, options(), origin).address, null)
})

test('call options stay on the projection and a daily review cannot become a call', () => {
    const existing = startEdit(callRoutine({ threadMode: 'daily_review' }), owner)
    assert.equal(saveWrite(changeDraft(existing, { prompt: 'Review the alert.' }), options()).trigger, 'call')
    const draft = startCreate(owner, 'Europe/Berlin', true)
    const projection = projectDraft(draft, owner, options(), origin)
    assert.equal(projection.startsShown, false)
    assert.equal(draft.fields.threadMode, 'daily_review')
    assert.throws(() => changeDraft(draft, { trigger: 'call' }), /daily review/)
    const called = changeDraft(startCreate(owner, 'UTC'), { prompt: 'Handle the inbound event.', trigger: 'call' })
    const shown = projectDraft(called, owner, options(), origin)
    assert.equal(shown.called, true)
    assert.equal(shown.options.maxCallsPerHour, 30)
    assert.equal(shown.options.callsADayCap, 100)
    assert.equal(shown.call.address, null)
    assert.equal(shown.problem, null)
})

test('the secret is held once, asked about before an uncopied close, and never kept on the row', () => {
    const created = callRoutine({ callSecret: onceSecret })
    const taken = takeReveal(created, origin)
    assert.equal(taken.reveal.secret, onceSecret)
    assert.equal(taken.reveal.address, 'https://example.com/api/calls/abc123')
    assert.equal('callSecret' in taken.row, false)
    assert.equal(holdsSecret(taken.row), false)
    assert.equal(holdsSecret(listedRow(created)), false)
    assert.equal('callSecret' in withoutSecret(created), false)

    let hold = holdReveal(emptySecret(), created, origin)
    assert.equal(hold.revealed.secret, onceSecret)
    assert.equal(hold.copied, false)
    const asked = closeSecret(hold)
    assert.equal(asked.closed, false)
    assert.equal(asked.hold.askingToLeave, true)
    hold = backToSecret(asked.hold)
    assert.equal(hold.askingToLeave, false)
    hold = markSecretCopied(hold)
    const closed = closeSecret(hold)
    assert.equal(closed.closed, true)
    assert.equal(closed.hold.revealed, null)
    assert.equal(holdsSecret(closed.hold), false)

    hold = holdReveal(emptySecret(), created, origin)
    const first = closeSecret(hold)
    const left = closeSecret(first.hold)
    assert.equal(left.closed, true)
    assert.equal(left.hold.revealed, null)

    assert.throws(() => askReplaceSecret(emptySecret(), callRoutine(), admin, options()), /Only the creator/)
    hold = askReplaceSecret(emptySecret(), callRoutine(), owner, options())
    assert.equal(hold.confirmingReplace, ids.callRoutine)
    hold = cancelReplace(hold)
    assert.equal(hold.confirmingReplace, null)
    assert.throws(() => askReplaceSecret(emptySecret(), timeRoutine(), owner, options()), /started by a call/)
    const showing = holdReveal(emptySecret(), created, origin)
    assert.throws(() => askReplaceSecret(showing, callRoutine(), owner, options()), /secret that is showing/)
    assert.equal(howToCall('https://example.com/api/calls/abc123').includes(onceSecret), false)
})

test('cancel, discard, and switch keep a dirty draft until it is discarded, and refuse to drop a showing secret', () => {
    let state = openAuthoring(emptyAuthoring(), { kind: 'create' }, owner, 'UTC')
    assert.equal(state.draft.enabled, false)
    state = { ...state, draft: changeDraft(state.draft, { prompt: 'Handle the inbound event.' }) }
    const asked = cancelAuthoring(state, owner, 'UTC')
    assert.equal(asked.askingDiscard, true)
    assert.equal(asked.draft.fields.prompt, 'Handle the inbound event.')
    const kept = keepEditing(asked)
    assert.equal(kept.askingDiscard, false)
    assert.equal(kept.draft.fields.prompt, 'Handle the inbound event.')
    const discarded = confirmDiscard(asked, owner, 'UTC')
    assert.equal(discarded.draft, null)

    const saved = callRoutine()
    state = openAuthoring(emptyAuthoring(), { kind: 'edit', routine: saved }, owner, 'UTC')
    state = { ...state, draft: changeDraft(state.draft, { prompt: 'Changed.' }) }
    const switching = switchAuthoring(state, { kind: 'create' }, owner, 'UTC')
    assert.equal(switching.askingDiscard, true)
    assert.equal(switching.pending.kind, 'create')
    const next = confirmDiscard(switching, owner, 'UTC')
    assert.equal(next.draft.id, null)
    assert.equal(next.draft.fields.prompt, '')

    const revealed = {
        ...emptyAuthoring(),
        secret: holdReveal(emptySecret(), callRoutine({ callSecret: onceSecret }), origin),
    }
    assert.throws(() => openAuthoring(revealed, { kind: 'create' }, owner, 'UTC'), /secret that is showing/)
    const left = { ...revealed, secret: leaveSecret(revealed.secret) }
    const opened = openAuthoring(left, { kind: 'create' }, owner, 'UTC')
    assert.equal(opened.draft.id, null)
    assert.equal(holdsSecret(opened), false)
})
