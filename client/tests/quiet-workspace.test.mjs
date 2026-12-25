import assert from 'node:assert/strict'
import test from 'node:test'
import { characterHue, officeLooks, readCharacter } from '../src/character.ts'
import { desktopLayout, desktopTheme } from '../src/desktop.ts'
import { messagePreview, toolGroups } from '../src/messageReading.ts'
import { builtinThemes, defaultThemeId } from '../src/palette.ts'
import { charactersFor } from '../src/poses.ts'
import { contrast } from '../src/themeColor.ts'
import { resolvePalette } from '../src/themeTokens.ts'
import { dayHeading, timestamp } from '../src/timestamp.ts'
import { dock, workspaceNavigation } from '../src/screenRoutes.ts'
import { defaults, readingStyle } from '../src/typing.ts'

const catalog = builtinThemes()
const office = catalog.find(choice => choice.id === defaultThemeId)
const daybreak = catalog.find(choice => choice.id === 'daybreak')

test('Front Office keeps text readable and the user bubble neutral in every mode and accent', () => {
    assert.equal(defaultThemeId, 'front-office')
    assert.deepEqual(office.variants.map(variant => variant.id), ['theme', 'orange', 'green'])
    for (const mode of ['light', 'dark', 'black']) {
        for (const variant of office.variants) {
            const c = variant[mode]
            assert.ok(c.quiet && c.document)
            assert.equal(c.mine, office.variants[0][mode].mine)
            assert.ok(contrast(c.on, c.intent) >= 4.5)
            for (const look of officeLooks) {
                const { accent, action } = c.characters[characterHue[look.color]]
                assert.ok(contrast(accent, action) >= 4.5 && contrast(accent, c.panel) >= 4.5)
            }
            assert.ok(contrast(c.ink, c.base) >= 7)
            for (const surface of [c.base, c.panel, c.card, c.over, c.mine]) {
                for (const ink of [c.ink, c.sub, c.caption, c.intent, c.success, c.error, c.warning, c.live, c.delegation]) {
                    assert.ok(contrast(ink, surface) >= 4.5, [mode, variant.id, ink, surface].join(' '))
                }
            }
        }
    }
})

test('system mode, saved layouts, larger text and static motion resolve independently', () => {
    const style = { themeId: defaultThemeId, mode: 'system', accent: 'theme' }
    const c = resolvePalette(style, catalog, true, daybreak, { reducedMotion: true, readingScale: 2 })
    assert.ok(c.light && !c.motion.animate)
    assert.equal(c.motion.breath, 0)
    assert.equal(c.motion.travel, 0)
    const desk = desktopLayout(1600, false, 1, 'Regular', c.quiet)
    assert.equal(desk.column - desk.inset * 2, 720)
    assert.equal(desktopTheme(c, desk).type.reading.fontSize, 32)
    assert.equal(readingStyle({ ...defaults, layout: 'Bubbles' }, c.document, desk).document, false)
    assert.equal(readingStyle({ ...defaults, width: 'Wide' }, c.document, desk).maxWidth, desk.wideColumn)
    assert.equal(readingStyle({ ...defaults, width: 'Full' }, c.document, desk).maxWidth, undefined)
    for (const themeId of ['daybreak', 'unknown']) {
        assert.equal(resolvePalette({ ...style, themeId }, catalog, false, daybreak).base, daybreak.variants[0].dark.base)
    }
})

test('the same bot keeps its automatic appearance as the crew is reordered', () => {
    const crew = officeLooks.map((look, index) => {
        assert.deepEqual(readCharacter(look), look)
        return { id: 'abcdef' + index }
    })
    const choices = charactersFor(crew, officeLooks.length)
    assert.equal(new Set(choices.values()).size, crew.length)
    assert.deepEqual(charactersFor(crew.toReversed(), officeLooks.length), choices)
})

test('inbox excerpts stay bounded, skip withheld and pending rows, and preserve literal user text', () => {
    const reply = { role: 'assistant', text: '  **Sample**\n response ' }
    assert.equal(messagePreview(reply), 'Sample response')
    assert.equal(messagePreview({ ...reply, role: 'user' }), '**Sample** response')
    assert.equal(messagePreview({ ...reply, text: 'a'.repeat(1000) }).length, 80)
    for (const patch of [{ withheld: true }, { pending: true }, { role: 'tool' }]) {
        assert.equal(messagePreview({ ...reply, ...patch }), undefined)
    }
    assert.equal(messagePreview(), undefined)
})

test('local midnight separates tool history and keeps the chosen message time format', () => {
    const row = { role: 'assistant', tools: [{}], files: [], runId: 'sample' }
    const late = new Date(2026, 2, 2, 23, 58).toISOString()
    const early = new Date(2026, 2, 3, 0, 1).toISOString()
    const history = toolGroups([late, late, early].map((createdAt, id) => ({ ...row, createdAt, id })))
    assert.deepEqual(history.positions, [0, 2])
    assert.equal(history.groups.get(0).length, 2)
    assert.equal(dayHeading(late, late), '')
    assert.ok(dayHeading(early, late))
    assert.equal(timestamp(late, Date.parse(early), 'Relative'), '3 minutes ago')
    assert.equal(timestamp(late, Date.parse(early), 'TwentyFourHour'), '23:58')
    assert.match(timestamp(late, Date.parse(early), 'TwelveHour'), /^11:58\sPM$/)
})

test('the dock always names four places and keeps Knowledge and Skills on their phone paths', () => {
    assert.deepEqual(dock, ['Chats', 'Jump', 'More', 'Settings'])
    const phone = tab => workspaceNavigation(tab, false, defaults.moreOpen)
    const places = ['Projects', 'Files', 'Pages', 'Crew', 'Connections', 'Computers']
    assert.deepEqual(phone('Chats').places, places)
    for (const place of places) assert.equal(phone(place).current, place)
    assert.equal(phone('Knowledge').at, 'Settings')
    assert.equal(phone('Skills').current, undefined)
    assert.equal(workspaceNavigation('Chats', true, defaults.moreOpen).expanded, false)
})
