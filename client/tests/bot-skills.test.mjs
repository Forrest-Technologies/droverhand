import test from 'node:test'
import assert from 'node:assert/strict'
import { findSections, groups, sections } from '../src/editorSections.ts'
import { skillSwitches } from '../src/skills.ts'

const skill = (id) => ({ id, name: id, description: 'Does ' + id })
const library = [skill('a'), skill('b'), skill('c')]

test('every skill in the space has a switch that says whether this bot has it', () => {
    const { rows, full } = skillSwitches(library, { skills: [skill('b')], maxSkills: null })
    assert.deepEqual(rows.map(row => [row.skill.id, row.on, row.locked]),
        [['a', false, false], ['b', true, false], ['c', false, false]])
    assert.equal(full, undefined)
    assert.deepEqual(skillSwitches([], { skills: [], maxSkills: 0 }), { full: undefined, rows: [] })
})

test('at the limit only the switches that are on still move', () => {
    const { rows, full } = skillSwitches(library, { skills: [skill('a'), skill('c')], maxSkills: 2 })
    assert.deepEqual(rows.map(row => row.locked), [false, true, false])
    assert.equal(full, 'This bot has the most skills this server allows (2).')
    // A limit lowered below what a bot has still lets a person switch one off.
    assert.deepEqual(skillSwitches(library, { skills: library, maxSkills: 1 }).rows.map(row => row.locked),
        [false, false, false])
})

test('the editor has a Skills section under Work and access, found by what a person calls it', () => {
    assert.equal(sections.skills[0], 'Skills')
    assert.ok(groups.find(([title]) => title === 'Work and access')[1].includes('skills'))
    const summaries = Object.fromEntries(Object.keys(sections).map(key => [key, '']))
    for (const words of ['skill', 'how-to', 'steps']) assert.ok(findSections(words, summaries).includes('skills'), words)
})
