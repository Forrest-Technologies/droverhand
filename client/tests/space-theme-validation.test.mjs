import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { extensionChoices, readSpaceThemes } from '../src/spaceThemes.ts'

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

const offered = (records) => readSpaceThemes(records).map((theme) => theme.id)
const accepts = (change) => offered([record(sample(change))]).length === 1

test('a valid file from the repository is offered with its own name and parsed theme', () => {
    const theme = sample()
    const given = record(theme, { name: 'Another name' })
    assert.deepEqual(readSpaceThemes([given]), [{ ...given, name: 'Sample dusk', theme }])
})

test('bounds that depend on other values are accepted at their edges', () => {
    const changes = {
        faceted: (t) =>
            Object.assign(t.shape, {
                corners: 'faceted',
                cut: { control: 4, frame: 16 },
                radius: { control: 0, card: 16, sheet: 16 },
            }),
        ticked: (t) =>
            Object.assign(t.shape, {
                corners: 'ticked',
                registration: true,
                cut: { control: 10, frame: 8 },
                radius: { control: 0, card: 0, sheet: 0 },
            }),
        square: (t) => Object.assign(t.shape, { corners: 'square', radius: { control: 2, card: 12, sheet: 16 } }),
        'no bloom': (t) => {
            t.motion.bloom = 0
            t.characters.visor = 'outlined'
        },
        'reading face and suits': (t) => {
            t.type.reading = 'literata'
            t.suits = ['large-text', 'reduced-motion']
        },
        document: (t) => (t.surfaces.conversation = 'document'),
        'smallest targets': (t) => {
            t.density.control = { pointer: 32, touch: 44 }
            t.density.row = { pointer: 32, touch: 44 }
        },
    }
    for (const [name, change] of Object.entries(changes)) assert.ok(accepts(change), name)
})

test('each invalid mutation of the file is left out', () => {
    const changes = {
        format: (t) => (t.format = 2),
        'missing key': (t) => delete t.motion.live,
        'unknown key': (t) => (t.url = 'https://example.invalid/theme.css'),
        'shadow key': (t) => (t.shape.shadow = 1),
        'missing color': (t) => delete t.light.color.ok,
        'short color': (t) => (t.dark.color.line = '#fff'),
        'color with newline': (t) => (t.dark.color.line += '\n'),
        'id with digits': (t) => (t.id = 'dusk-2'),
        'long id': (t) => (t.id = 'a'.repeat(41)),
        'blank name': (t) => (t.name = '  '),
        'control character': (t) => (t.name = 'Dusk\u0007'),
        'long intent': (t) => (t.intent = 'a'.repeat(121)),
        'unknown face': (t) => (t.type.interface = 'comic'),
        'machine face for text': (t) => (t.type.reading = t.type.machine),
        'repeated suit': (t) => (t.suits = ['large-text', 'large-text']),
        'five steps': (t) => t.type.scale.pop(),
        'flat scale': (t) => (t.type.scale[1] = t.type.scale[0]),
        'large base': (t) => (t.type.scale = [12, 14, 17, 18, 22, 30]),
        'weight order': (t) => (t.type.weights.label = t.type.weights.body),
        'weight step': (t) => (t.type.weights.heading = 650),
        'string number': (t) => (t.density.spacing = '1'),
        'dense spacing': (t) => (t.density.spacing = 0.8),
        'fraction of a pixel': (t) => (t.density.control.pointer = 36.5),
        'small pointer control': (t) => (t.density.control.pointer = 31),
        'small touch control': (t) => (t.density.control.touch = 43),
        'small pointer row': (t) => (t.density.row.pointer = 31),
        'small touch row': (t) => (t.density.row.touch = 43),
        'cut on rounded corners': (t) => (t.shape.cut.frame = 8),
        'radius outside corners': (t) => (t.shape.radius.card = 11),
        'registration without ticks': (t) => (t.shape.registration = true),
        'texture strength without texture': (t) => (t.surfaces.yard.strength = 0.2),
        'no bloom with band visor': (t) => (t.motion.bloom = 0),
        'text contrast': (t) => (t.light.color['text-3'] = t.light.color['bg-1']),
        'hue contrast': (t) => (t.dark.color['hue-7'] = t.dark.color['bg-2']),
        'on-accent contrast': (t) => (t.dark.color['on-accent'] = t.dark.color.ember),
        'visor contrast': (t) => (t.light.color['visor-failed'] = t.light.color['head-4']),
        'near accent hues': (t) => (t.dark.color.ion = t.dark.color.ember),
        // Every dark-mode pair passes with the light colors, but not once a surface turns black.
        'black mode contrast': (t) => (t.dark = structuredClone(t.light)),
    }
    for (const [name, change] of Object.entries(changes)) assert.equal(accepts(change), false, name)
})

test("a person's bubble is checked only where the conversation is bubbles", () => {
    // Secondary text that reads on every surface but not on the tint of the accent.
    const dim = (t) => (t.dark.color['text-2'] = '#939BA8')
    assert.equal(accepts(dim), false)
    assert.ok(
        accepts((t) => {
            dim(t)
            t.surfaces.conversation = 'document'
        }),
    )
})

test('text that is not a theme file, or is over 32 KB, is left out', () => {
    const theme = sample()
    const padded = (bytes) => JSON.stringify(theme).padEnd(bytes, ' ')
    for (const file of ['', '{', 'null', '[]', '"theme"', '['.repeat(30000), padded(32 * 1024 + 1)]) {
        assert.deepEqual(offered([record(theme, { file })]), [], file.slice(0, 20))
    }
    assert.deepEqual(offered([record(theme, { file: padded(32 * 1024) })]), ['sample-dusk'])
})

test('reserved and mismatched ids are left out', () => {
    for (const id of ['front-office', 'night-yard', 'green-screen', 'daybreak']) {
        assert.deepEqual(offered([record(sample(undefined, id))]), [], id)
    }
    assert.deepEqual(offered([record(sample(), { id: 'sample-dawn' })]), [])
})

test('a bad record does not hide the others, and the first valid copy of an id is kept', () => {
    const broken = sample((t) => (t.format = 2))
    const records = [
        null,
        'record',
        { id: 'sample-dusk' },
        record(broken),
        record(sample(), { source: 'First' }),
        record(sample(), { source: 'Second' }),
        record(sample(undefined, 'sample-dawn')),
    ]
    assert.deepEqual(
        readSpaceThemes(records).map((theme) => [theme.id, theme.source]),
        [
            ['sample-dusk', 'First'],
            ['sample-dawn', 'Sample extension'],
        ],
    )
})

test('only validated files become choices, with the checked black surfaces, contrast roles and layout', () => {
    const theme = sample()
    const bad = sample(t => { t.dark.color.ember = t.dark.color['bg-0'] }, 'bad')
    const choices = extensionChoices([record(bad), record(theme, { name: 'Untrusted label' }), record(theme)])
    assert.equal(choices.length, 1)
    assert.equal(choices[0].source, 'Sample extension')
    assert.equal(choices[0].name, theme.name)
    const { light, dark, black } = choices[0].variants[0]
    assert.equal(black.base, '#000000')
    assert.deepEqual([black.panel, black.card, black.over], [dark.base, dark.panel, dark.card])
    assert.equal(black.light, false)
    for (const [palette, colors] of [[light, theme.light.color], [dark, theme.dark.color], [black, theme.dark.color]]) {
        assert.equal(palette.ink, colors.text)
        assert.equal(palette.on, colors['on-accent'])
        assert.equal(palette.intent, colors.ember)
        assert.equal(palette.live, colors.ion)
        assert.equal(palette.delegation, colors.violet)
        assert.equal(palette.error, colors.danger)
        assert.equal(palette.warning, colors.warn)
        assert.equal(palette.success, colors.ok)
        assert.equal(palette.document, false)
        assert.notEqual(palette.mine, palette.card)
    }
    theme.surfaces.conversation = 'document'
    const variant = extensionChoices([record(theme)])[0].variants[0]
    for (const palette of [variant.light, variant.dark, variant.black]) {
        assert.equal(palette.document, true)
        assert.equal(palette.mine, palette.card)
    }
})
