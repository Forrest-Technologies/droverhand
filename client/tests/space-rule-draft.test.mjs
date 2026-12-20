import assert from 'node:assert/strict'
import test from 'node:test'
import { ApiError } from '../src/http.ts'
import { conditionChoices, draftProblem } from '../src/ruleDraft.ts'
import { impact, spaceBody, spaceRuleFailure } from '../src/spaceRuleDraft.ts'

const options = { writtenPatterns: false, sentenceRules: 'turned_off' }
const judgment = { kind: 'judged', statement: 'Sample outside recipient', minConfidence: 0.875 }
const item = {
    name: 'Sample judgment', checkpoint: 'before_reply', effect: 'block',
    conditions: [judgment], position: 0, enabled: true, locked: false, offFor: ['sample'],
}

test('space drafts retain saved judgments, explicit lock state and zero position without writing exceptions', () => {
    const body = spaceBody(item)
    const { offFor, ...expected } = item
    assert.deepEqual(body, expected)
    assert.equal(draftProblem(body, options, 'space'), '')
    assert.ok(draftProblem(body, options))
    assert.ok(draftProblem({ ...body, checkpoint: 'after_tool' }, options, 'space'))
    assert.equal(spaceBody({ ...item, locked: true, position: 4 }).position, 4)
})

test('space conditions exclude specific tools, named lists and new judgments even if sentence drafting is offered', () => {
    const rule = { ...item, conditions: [], checkpoint: 'before_tool' }
    const choices = conditionChoices(rule, { ...options, sentenceRules: 'available' }, 'space')
    for (const key of ['tool_is', 'not_in_list', 'judged', 'text_matches']) assert.ok(!choices.includes(key))
    for (const key of ['tool_kind', 'addresses']) assert.ok(choices.includes(key))
    assert.ok(conditionChoices(rule, { ...options, writtenPatterns: true }, 'space').includes('text_matches'))
})

test('lock review warns of lost exceptions even when the rule is disabled', () => {
    const body = spaceBody(item)
    assert.match(impact(body, item), /stay off for 1 bot\./)
    assert.match(impact({ ...body, locked: true }, item), /clears exceptions for 1 bot\./)
    const disabled = impact({ ...body, locked: true, enabled: false }, { ...item, offFor: ['a', 'b'] })
    assert.match(disabled, /2 bots\./)
    assert.match(disabled, /off for everyone/)
    assert.doesNotMatch(impact({ ...body, locked: true }), /exceptions/)
})

test('space rule recovery distinguishes access, missing rows and conflicts without echoing server details', () => {
    for (const [status, words] of [[403, /owners/], [404, /no longer/], [409, /changed/], [503, /confirm/]]) {
        const message = spaceRuleFailure(new ApiError(status, 'Sample internal detail'), true)
        assert.match(message, words)
        assert.doesNotMatch(message, /internal/)
    }
    assert.match(spaceRuleFailure(new TypeError(), false), /try again/)
})
