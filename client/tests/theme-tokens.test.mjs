import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { builtinThemes } from '../src/palette.ts'
import { extensionChoices, readSpaceThemes } from '../src/spaceThemes.ts'
import { contrast } from '../src/themeColor.ts'
import { fontFamily, resolvePalette } from '../src/themeTokens.ts'
import { duplicateKey, readThemeFile } from '../src/themeFile.ts'

const fixture = JSON.parse(readFileSync(new URL('../assets/daybreak.json', import.meta.url), 'utf8'))

function sample(change = () => {}, id = 'sample-dusk') {
    const theme = structuredClone(fixture)
    theme.id = id
    theme.name = 'Sample dusk'
    change(theme)
    return theme
}

const record = (theme, over = {}) => ({
    id: theme.id,
    name: theme.name,
    source: 'Sample extension',
    file: JSON.stringify(theme),
    ...over,
})

const surfaces = (colors) => [colors.base, colors.panel, colors.card, colors.over]

test('Daybreak resolves group, intent, type, density, motion, black mode and conversation tint', () => {
    const [choice] = builtinThemes()
    assert.equal(choice.id, 'daybreak')
    assert.equal(choice.group, 'professional')
    assert.equal(choice.intent, fixture.intent)
    assert.equal(choice.variants[0].id, 'theme')
    assert.equal(choice.variants[0].name, 'Theme color')
    const { light, dark, black } = choice.variants[0]
    assert.equal(black.base, '#000000')
    assert.deepEqual([black.panel, black.card, black.over], [dark.base, dark.panel, dark.card])
    assert.equal(dark.document, false)
    assert.notEqual(dark.mine, dark.card)
    assert.equal(dark.type.body.fontSize, fixture.type.scale[2])
    assert.equal(dark.type.title.fontSize, fixture.type.scale[5])
    assert.equal(dark.type.body.fontFamily, 'Inter, system-ui, sans-serif')
    assert.equal(dark.type.mono.fontFamily, 'JetBrains Mono, Menlo, monospace')
    assert.equal(dark.density.control.touch, 44)
    assert.equal(dark.density.space[0] >= 2, true)
    assert.equal(dark.motion.fast, 120)
    assert.equal(dark.motion.live, 'loop')
    assert.equal(dark.shape.corners, 'rounded')
    assert.equal(dark.characters.length, 12)
    assert.equal(light.light, true)
    for (const colors of [light, dark, black]) {
        for (const surface of surfaces(colors)) {
            assert.ok(contrast(colors.ink, surface) >= 4.5)
            assert.ok(contrast(colors.sub, surface) >= 4.5)
            assert.ok(contrast(colors.caption, surface) >= 4.5)
            assert.ok(contrast(colors.intent, surface) >= 4.5)
        }
        assert.ok(contrast(colors.ink, colors.mine) >= 4.5)
        assert.ok(contrast(colors.on, colors.intent) >= 4.5)
    }
})

test('Daybreak offers accents that stay apart from its own ember, ion and violet', () => {
    const ids = builtinThemes()[0].variants.map((variant) => variant.id)
    assert.deepEqual(ids, ['theme', 'orange', 'green'])
    const orange = builtinThemes()[0].variants.find((variant) => variant.id === 'orange')
    assert.notEqual(orange.dark.intent, builtinThemes()[0].variants[0].dark.intent)
    assert.equal(orange.dark.live, builtinThemes()[0].variants[0].dark.live)
    for (const colors of [orange.light, orange.dark, orange.black]) {
        for (const surface of surfaces(colors)) assert.ok(contrast(colors.intent, surface) >= 4.5)
        assert.ok(contrast(colors.on, colors.intent) >= 4.5)
    }
})

test('an extension theme carries type, reading fallback, density and motion onto Colors', () => {
    const theme = sample((file) => {
        file.type.reading = 'literata'
        file.type.interface = 'atkinson-hyperlegible-next'
        file.motion.live = 'fade'
        file.surfaces.conversation = 'document'
        file.group = 'expressive'
    })
    const [choice] = extensionChoices([record(theme)])
    assert.equal(choice.group, 'expressive')
    assert.equal(choice.intent, theme.intent)
    assert.equal(choice.source, 'Sample extension')
    const colors = choice.variants[0].dark
    assert.equal(colors.document, true)
    assert.equal(colors.mine, colors.card)
    assert.equal(colors.type.reading.fontFamily, fontFamily('literata', 'reading'))
    assert.equal(colors.type.interfaceFamily, 'Inter, system-ui, sans-serif')
    assert.doesNotMatch(colors.type.reading.fontFamily, /https?:|url\(|literata/i)
    assert.equal(colors.motion.live, 'fade')
    assert.equal(colors.density.composerLines, theme.density.composerLines)
})

test('reduced motion stills durations and loops, and a reading scale resizes type', () => {
    const catalog = builtinThemes()
    const appearance = { themeId: 'daybreak', mode: 'dark', accent: 'theme', liveness: 'trail-ticker' }
    const still = resolvePalette(appearance, catalog, false, catalog[0], { reducedMotion: true, avatarMotion: false })
    assert.equal(still.motion.reduced, true)
    assert.equal(still.motion.animate, false)
    assert.equal(still.motion.live, 'fade')
    assert.deepEqual([still.motion.fast, still.motion.base, still.motion.slow, still.motion.breath, still.motion.travel], [0, 0, 0, 0, 0])
    assert.equal(still.motion.bloom, catalog[0].variants[0].dark.motion.bloom)
    const larger = resolvePalette(appearance, catalog, false, catalog[0], { readingScale: 1.25 })
    assert.equal(larger.type.body.fontSize, Math.round(catalog[0].variants[0].dark.type.body.fontSize * 1.25 * 100) / 100)
    const avatar = resolvePalette(appearance, catalog, false, catalog[0], { avatarMotion: false })
    assert.equal(avatar.motion.breath, 0)
    assert.equal(avatar.motion.animate, true)
    assert.equal(avatar.motion.fast, 120)
})

test('an unknown theme falls back to Daybreak and a missing accent falls back to the theme color', () => {
    const catalog = builtinThemes()
    const missing = resolvePalette(
        { themeId: 'no-such-theme', mode: 'light', accent: 'blue', liveness: 'trail-ticker' },
        catalog,
        true,
        catalog[0],
    )
    assert.equal(missing.base, catalog[0].variants[0].light.base)
    assert.equal(missing.intent, catalog[0].variants[0].light.intent)
    const blue = resolvePalette(
        { themeId: 'daybreak', mode: 'dark', accent: 'blue', liveness: 'trail-ticker' },
        catalog,
        false,
        catalog[0],
    )
    assert.equal(blue.intent, catalog[0].variants[0].dark.intent)
})

test('untrusted or malformed files are left out one by one', () => {
    const good = sample()
    const cases = [
        record(sample((theme) => (theme.name = 'https://evil.example/theme'))),
        record(sample((theme) => (theme.intent = 'See url(https://evil.example)'))),
        record(sample((theme) => (theme.name = 'Dusk</style>'))),
        record(good, { file: '{"format":1,"format":1}' }),
        record(good, { file: JSON.stringify(good).replace('"name":"Sample dusk"', '"name":"Sample dusk","name":"Other"') }),
        record(sample((theme) => (theme.type.interface = 'comic'))),
    ]
    assert.deepEqual(readSpaceThemes(cases).map((theme) => theme.id), [])
    const mixed = readSpaceThemes([cases[0], record(good), cases[2]])
    assert.deepEqual(mixed.map((theme) => theme.id), ['sample-dusk'])
    assert.equal(readThemeFile(JSON.stringify(good))?.id, 'sample-dusk')
    assert.equal(duplicateKey('{"a":1,"a":2}'), true)
    assert.equal(duplicateKey(JSON.stringify(good)), false)
})

test('Crew surfaces, editor portraits and Chat controls keep readable, opaque identity tints', () => {
    const custom = sample(t => {
        t.light.color['hue-0'] = t.light.color['text-3']
        t.dark.color['head-1'] = t.dark.color['head-0']
    })
    const [extension] = extensionChoices([record(custom)])
    assert.ok(extension)
    for (const choice of [...builtinThemes(), extension]) {
        for (const variant of choice.variants) {
            for (const c of [variant.light, variant.dark, variant.black]) {
                assert.ok(c.characters.some(item => item.surface !== c.panel))
                for (const { surface, action, accent } of c.characters) {
                    for (const fill of [surface, action, c.over, c.card, c.panel]) {
                        assert.match(fill, /^#[a-f0-9]{6}$/i)
                        for (const ink of [accent, c.ink, c.sub, c.caption, c.intent, c.live, c.error, c.success, c.warning, c.delegation]) {
                            assert.ok(contrast(ink, fill) >= 4.5, ink + ' on ' + fill)
                        }
                    }
                }
            }
        }
    }
})
