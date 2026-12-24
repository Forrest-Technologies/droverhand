import test from 'node:test'
import assert from 'node:assert/strict'
import { desktopLayout, desktopTheme, settingsLayout } from '../src/desktop.ts'
import { defaults, readingStyle } from '../src/typing.ts'
import { createChatTyping } from '../src/chatTyping.ts'
import { memoryStore } from '../src/session.ts'
import { strongText, toolGroups } from '../src/messageReading.ts'
import { builtinThemes } from '../src/palette.ts'
import { resolvePalette } from '../src/themeTokens.ts'

test('desktop reading grows with the window and retains layout and width choices', () => {
    assert.equal(desktopLayout(360, false, 1, 'Regular'), undefined)
    const desk = desktopLayout(1280, false, 1, 'Regular')
    const large = desktopLayout(2000, false, 1, 'Roomy')
    assert.equal(readingStyle(defaults, false, desk).maxWidth, 960)
    assert.equal(readingStyle(defaults, false, large).maxWidth, 1100)
    assert.equal(readingStyle({ ...defaults, width: 'Full' }, false, large).maxWidth, undefined)
    const wide = readingStyle({ ...defaults, width: 'Wide', layout: 'Document' }, false, large)
    assert.ok(wide.document && wide.maxWidth > large.column)
    assert.equal(desk.rail, 320)
    assert.equal(large.rail, 340)
    assert.equal(desk.reading, 19)
    assert.equal(desk.leading, 29)
})

test('Catalyst zoom scales the desktop type without changing saved reading sizes or motion', () => {
    const [choice] = builtinThemes()
    const style = { themeId: choice.id, mode: 'dark', accent: 'theme' }
    for (const readingScale of [1, 1.25, 1.5, 2]) {
        const base = resolvePalette(style, [choice], false, choice, { readingScale, reducedMotion: true })
        const sizes = [0.8, 1, 1.5].map(zoom => {
            const layout = desktopLayout(1800, true, zoom, 'Regular')
            const next = desktopTheme(base, layout)
            assert.equal(next.motion.reduced, true)
            assert.ok(layout.target >= 44)
            assert.ok(next.type.reading.lineHeight >= next.type.reading.fontSize * 1.4)
            return next.type.reading.fontSize
        })
        assert.ok(sizes[0] < sizes[1] && sizes[1] < sizes[2])
        assert.ok(sizes[1] >= 21)
        assert.equal(base.type.reading.fontSize, 16 * readingScale)
    }
})

test('settings use the window height and reserve room for text at desktop zoom', () => {
    assert.equal(settingsLayout(360, 800, false, 1, 1), undefined)
    const desk = settingsLayout(1280, 800, false, 1, 1)
    const tall = settingsLayout(1440, 1080, false, 1, 1)
    assert.ok(tall.instructions > desk.instructions && desk.instructions > 300)
    assert.ok(tall.steps > desk.steps && desk.steps > 500)
    assert.ok(desk.input.fontSize >= 17 && desk.writing.lineHeight >= desk.input.fontSize * 1.5)
    assert.ok(desk.inspector > 700 && desk.inspector < desk.page.maxWidth)
    assert.ok(settingsLayout(820, 800, false, 1, 1).inspector < 820)
    for (const mac of [true, false]) {
        const [small, normal, large] = [0.8, 1, 1.5].map(zoom => settingsLayout(1600, 1000, mac, zoom, 1))
        assert.ok(small.target >= 44)
        assert.ok(small.input.fontSize < normal.input.fontSize && normal.input.fontSize < large.input.fontSize)
        assert.ok(normal.text.sub.fontSize >= (mac ? 18 : 15))
        assert.ok(normal.railRatio <= 0.35)
        assert.ok(normal.input.fontSize >= (mac ? 21 : 17))
        assert.ok(large.inline > normal.inline && large.split > normal.split && large.twoColumns > normal.twoColumns)
        const accessibility = settingsLayout(1600, 1000, mac, 1, 2)
        assert.ok(accessibility.split > normal.split && accessibility.twoColumns > normal.workspace)
        assert.equal(accessibility.input.fontSize, normal.input.fontSize)
    }
})

test('sidebar width persists independently of existing local chat preferences', async () => {
    const store = memoryStore()
    await store.set('drover.chat.typing.v1', JSON.stringify({ width: 'Full', layout: 'Document' }))
    const settings = createChatTyping(store)
    assert.equal((await settings.read('sample')).sidebar, 'Regular')
    await settings.write('sample', { sidebar: 'Narrow' })
    await assert.rejects(settings.write('sample', { sidebar: 'invalid' }), /sidebar width/)
    assert.deepEqual(await createChatTyping(store).read('sample'), {
        ...defaults, layout: 'Document', width: 'Full', sidebar: 'Narrow',
    })
})

test('strong spans handle punctuation and repeated phrases while preserving literal code and partial input', () => {
    assert.deepEqual(strongText('Both **roads are closed**—try **Monday**.'), [
        { text: 'Both ', strong: false }, { text: 'roads are closed', strong: true },
        { text: '—try ', strong: false }, { text: 'Monday', strong: true }, { text: '.', strong: false },
    ])
    for (const text of ['**partial', '\\**escaped**', '`**code**`', '```\n**literal**\n```', '** a **', '****', '**no\n\nbreak**']) {
        assert.deepEqual(strongText(text), [{ text, strong: false }])
    }
})

test('tool summaries preserve repeats and per-message actions and never merge across turns or rich content', () => {
    const row = (id, extra) => ({
        id, role: 'assistant', runId: 'sample', tools: ['sample_read'], files: [], text: '', ...extra,
    })
    const a = row('a')
    const b = row('b', { tools: ['sample_read', 'sample_write'] })
    const next = row('c', { runId: 'other' })
    const { rows, groups, positions } = toolGroups([a, b, next])
    assert.deepEqual(rows, [a, next])
    assert.deepEqual(positions, [0, 2])
    assert.deepEqual(groups.get('a').flatMap(m => m.tools), ['sample_read', 'sample_read', 'sample_write'])
    assert.equal(toolGroups([a, b], 'sample').groups.size, 0)
    for (const extra of [{ text: 'Answer' }, { pending: true }, { withheld: true }, { quote: {} },
        { cards: [{}] }, { handoffs: [{}] }, { files: [{}] }, { suggestion: {} }, { outreach: {} },
        { role: 'user' }, { runId: undefined }, { reactions: [{}] }, { links: [{}] }]) {
        assert.equal(toolGroups([a, row('middle', extra), row('last')]).groups.size, 0)
    }
})
