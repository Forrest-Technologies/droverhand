import assert from 'node:assert/strict'
import test from 'node:test'
import { previewTheme, projectReading, readingHeading, sameTheme, themeGroups } from '../src/appearanceSettings.ts'
import { builtinThemes } from '../src/palette.ts'

test('only offered reading scales and boolean motion preferences enter the local record', () => {
    for (const readingScale of [1, 1.25, 1.5, 2]) {
        const reading = { readingScale, avatarMotion: false }
        assert.deepEqual(projectReading({ ...reading, accent: 'green' }), reading)
    }
    for (const value of [null, {}, { readingScale: 1, avatarMotion: 'false' },
        ...[0, -1, 1.1, 2.1, NaN, Infinity, '1'].map(readingScale => ({ readingScale, avatarMotion: true }))]) {
        assert.throws(() => projectReading(value), /text and motion/)
    }
})

test('the picker omits single group headings and keeps professional before expressive', () => {
    const plain = { id: 'plain', group: 'professional' }
    const other = { id: 'other', group: 'expressive' }
    const older = { id: 'older' }
    assert.deepEqual(themeGroups([other]), [{ title: '', items: [other] }])
    assert.deepEqual(themeGroups([older, plain]), [{ title: '', items: [older, plain] }])
    assert.deepEqual(themeGroups([other, plain, older]), [
        { title: 'Professional', items: [plain, older] }, { title: 'Expressive', items: [other] },
    ])
})

test('reselecting the same theme keeps the accent, switching resets it without changing mode or liveness', () => {
    const [day] = builtinThemes()
    const before = { themeId: day.id, mode: 'black', accent: 'green', liveness: 'edge' }
    assert.equal(previewTheme(before, day), before)
    const other = previewTheme(before, { ...day, id: 'sample' })
    assert.deepEqual(other, { themeId: 'sample', mode: 'black', accent: 'theme', liveness: 'edge' })
    assert.equal(sameTheme(before, other), false)
    assert.equal(sameTheme(before, { ...before, mode: 'dark' }), false)
    assert.equal(sameTheme(before, { ...before, accent: 'theme' }), false)
    assert.equal(sameTheme(before, { ...before, liveness: 'all' }), true)
})

test('oversize extension headings fall back to reading metrics without losing their weight', () => {
    const { reading, heading } = builtinThemes()[0].variants[0].dark.type
    assert.equal(readingHeading(heading, reading), heading)
    const excessive = { ...heading, fontSize: 20000, lineHeight: 25000, letterSpacing: -300 }
    assert.deepEqual(readingHeading(excessive, reading), { ...reading, fontWeight: heading.fontWeight })
})
