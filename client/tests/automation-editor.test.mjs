import test from 'node:test'
import assert from 'node:assert/strict'
import { cronFor, readSchedule, scheduleWords } from '../src/routineSchedule.ts'
import { allowedEffects, conditionChoices, draftProblem, sentence } from '../src/ruleDraft.ts'

test('schedule choices round-trip five-field cron and keep unfamiliar expressions custom', () => {
    for (const [cron, frequency] of [
        ['0 9 * * *', 'daily'],
        ['30 16 * * 1-5', 'weekdays'],
        ['5 0 * * 0,2,4', 'days'],
        ['45 23 31 * *', 'monthly'],
        ['0 */4 * * *', 'hours'],
        ['1,30 10 * 1-7 MON-FRI', 'custom'],
        ['10 * * * *', 'custom'],
    ]) {
        const choice = readSchedule(cron)
        assert.equal(choice.frequency, frequency)
        assert.equal(cronFor(choice), cron)
    }
    assert.equal(scheduleWords('5 9 * * 1-5', 'UTC'), 'Weekdays at 09:05 in UTC')
    assert.equal(scheduleWords('5 9 * * 0,1', 'UTC'), 'Sun, Mon at 09:05 in UTC')
})

test('incomplete preset edits never fall back to a broader schedule', () => {
    const daily = readSchedule()
    for (const edit of [
        { time: '24:00' },
        { time: '09:65' },
        { frequency: 'days', days: [] },
        { frequency: 'hours', interval: '0' },
        { frequency: 'monthly', monthDay: '*' },
    ])
        assert.equal(cronFor({ ...daily, ...edit }), '')
})

const settings = { writtenPatterns: false, sentenceRules: 'available' }
const base = {
    name: 'Check invitations',
    checkpoint: 'before_tool',
    conditions: [],
    effect: 'block',
    enabled: true,
}
const text = { kind: 'text_contains', entries: ['guest list'] }
const judgment = { kind: 'judged', statement: 'Check invitations', minConfidence: 0.8 }

test('rule choices respect the moment, available patterns, model and effect combinations', () => {
    assert.deepEqual(allowedEffects(base), ['ask', 'block', 'stop'])
    const reply = { ...base, checkpoint: 'before_reply', conditions: [text] }
    assert.deepEqual(allowedEffects(reply), ['block', 'redact', 'stop'])
    assert.deepEqual(allowedEffects({ ...reply, checkpoint: 'message_arrives' }), ['block', 'stop'])
    assert.deepEqual(allowedEffects({ ...reply, conditions: [text, judgment] }), ['block', 'stop'])
    assert.ok(conditionChoices(base, settings).includes('judged'))
    assert.ok(!conditionChoices({ ...base, conditions: [judgment] }, settings).includes('judged'))
    assert.ok(!conditionChoices(base, { ...settings, sentenceRules: 'turned_off' }).includes('judged'))
    assert.ok(!conditionChoices(base, settings).includes('text_matches'))
    assert.ok(conditionChoices(base, { ...settings, writtenPatterns: true }).includes('text_matches'))
    assert.ok(!conditionChoices(reply, settings).includes('tool_is'))
    assert.match(sentence(reply), /guest list \(catches common forms\)/)
})

test('rule edits cannot silently broaden a named list or use unavailable judgment', () => {
    const named = { kind: 'not_in_list', argument: 'to, cc, bcc', entries: ['club'] }
    const tool = { kind: 'tool_is', tools: ['invite'] }
    const check = (...conditions) => draftProblem({ ...base, conditions }, settings)
    assert.ok(check(named))
    assert.ok(check(tool, { ...named, argument: '' }))
    assert.equal(check(tool, named), '')
    assert.ok(check({ ...text, entries: ['a', ''] }))
    assert.ok(check({ ...judgment, minConfidence: 0.49 }))
    assert.equal(check({ ...judgment, minConfidence: 0.99 }), '')
    assert.ok(draftProblem({ ...base, conditions: [judgment] }))
    assert.ok(draftProblem({ ...base, checkpoint: 'after_tool', conditions: [judgment] }, settings))
})
