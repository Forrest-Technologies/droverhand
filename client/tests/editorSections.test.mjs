import test from 'node:test'
import assert from 'node:assert/strict'
import { findSections, sections } from '../src/editorSections.ts'

const summaries = Object.fromEntries(Object.keys(sections).map((key) => [key, '']))
test('the unfiltered profile exposes every section and supports finding hidden fields by name', () => {
    assert.deepEqual(findSections(' ', summaries), Object.keys(sections))
    assert.deepEqual(findSections('live calls', summaries), ['voice', 'avatar'])
    assert.deepEqual(findSections('character', summaries), ['look', 'behavior'])
    for (const [term, key] of Object.entries({
        'Bot handle': 'profile',
        'shared instructions': 'instructions',
        'picture character': 'look',
        'read aloud': 'voice',
        video: 'avatar',
        connection: 'model',
        'model chain': 'fallbacks',
        'backup order': 'fallbacks',
        'MAX tokens': 'limits',
        'recent messages': 'compaction',
        'sliding window': 'compaction',
        'percent threshold': 'compaction',
        'note characters': 'behavior',
        'judged checks': 'runs',
        'model calls': 'runs',
        'run tokens': 'runs',
        'build limits': 'team',
        'levels beneath': 'team',
        'suggest rules': 'behavior',
        risky: 'approvals',
        grants: 'tools',
        sandbox: 'sandbox',
        'allowed hosts': 'sandbox',
        'idle timeout': 'sandbox',
        desktop: 'sandbox',
        'screen reader': 'model',
        'chat image reader': 'model',
        'reasoning effort': 'model',
        simli: 'avatar',
        'inherited checks': 'rules',
        schedule: 'routines',
        'try sentence': 'rules',
        cron: 'routines',
        'time zone': 'routines',
        remove: 'team',
    }))
        assert.deepEqual(findSections(term, summaries), [key])
})
test('search follows draft values and keeps a real empty state', () => {
    assert.deepEqual(findSections('orion', summaries), [])
    assert.deepEqual(findSections(' Orion ', { ...summaries, model: 'local/orion' }), ['model'])
})
