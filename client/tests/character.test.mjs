import assert from 'node:assert/strict'
import test from 'node:test'
import { colors, families, expressions, presets, randomCharacter, readCharacter, sameCharacter, tilts } from '../src/character.ts'
import { projectBots } from '../src/view.ts'
import { groups, sections, findSections } from '../src/editorSections.ts'

test('all editable combinations survive the wire and have unambiguous identity', () => {
    const identities = new Set()
    for (const family of families) for (const color of colors)
        for (const expression of expressions) for (const tilt of tilts) {
            const look = { family, color, expression, tilt }
            const copy = readCharacter(JSON.parse(JSON.stringify(look)))
            assert.deepEqual(copy, look)
            assert.ok(sameCharacter(copy, look))
            identities.add(JSON.stringify(copy))
            for (const roll of [0, 0.999]) {
                const next = randomCharacter(look, () => roll)
                assert.notEqual(next.family, family)
                assert.notEqual(next.color, color)
                assert.deepEqual(readCharacter(next), next)
            }
        }
    assert.equal(identities.size, 288)
})

test('Crew and chat receive the saved look per bot and retain the default for older or unknown shapes', () => {
    const samples = [presets.orbit, undefined, { ...presets.fox, family: 'unknown' }, {}, null, presets.sprout]
    const projected = projectBots(samples.map((character, id) => ({
        name: 'Sample', id: String(id), handle: 'sample-' + id, status: 'active', model: 'sample', avatar: { character },
    })))
    assert.deepEqual(projected.map(bot => bot.character), [presets.orbit, undefined, undefined, undefined, undefined, presets.sprout])
})

test('every setting has one destination including advanced and sandbox controls', () => {
    const navigation = ['look', 'profile', ...groups.flatMap(([, keys]) => keys)]
    assert.deepEqual(navigation.sort(), Object.keys(sections).sort())
    const summaries = Object.fromEntries(navigation.map(key => [key, '']))
    for (const word of ['family', 'color', 'tilt', 'sprout', 'randomize']) {
        assert.deepEqual(findSections(word, summaries), ['look'])
    }
})
