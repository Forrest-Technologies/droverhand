import test, { mock } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { createWindowsFileOperations } from '../src/windowsFiles.ts'
import { composerKeys } from '../src/composerKeys.windows.ts'
import { fillStyle, turnStyle } from '../src/windowsFill.ts'
import { windowsMedia } from '../src/windowsMedia.ts'
import { added, announcer, textOf } from '../src/windowsLive.ts'
import { terminalKey, screenKey } from '../src/sandboxKeys.ts'
import { screenKeys } from '../src/screenKeys.windows.ts'
import { wheelLinesOf } from '../src/screenAccess.ts'

test('a dropped file is read by its ticket and a closed save dialog reports a cancelled save', async () => {
    const calls = []
    const files = createWindowsFileOperations({
        async pick(ticket) {
            calls.push(['pick', ticket])
            return ticket === 7 ? { localId: 'w1', name: 'a.txt', size: 3, contentType: 'text/plain' } : null
        },
        read: async () => 'YWJj',
        release: async (id) => void calls.push(['release', id]),
        async save(name, bytes) {
            calls.push(['save', name, bytes])
            return name !== 'closed.txt'
        },
    })
    assert.equal(await files.pick({ purpose: 'attachment' }), null)
    const picked = await files.pick({ purpose: 'attachment', ticket: 7 })
    assert.equal(picked.name, 'a.txt')
    assert.equal(await files.save({ name: 'closed.txt', bytes: new Uint8Array([97]) }), false)
    assert.equal(await files.save({ name: ' ', bytes: new Uint8Array([97]) }), undefined)
    assert.deepEqual(calls, [['pick', 0], ['pick', 7], ['save', 'closed.txt', 'YQ=='], ['save', 'download', 'YQ==']])
})

test('a live face that is not a JPEG is refused and leaves the picture alone', () => {
    const shown = []
    const media = windowsMedia({ snapshot: () => 'sound' }, (jpeg) => shown.push(jpeg))
    assert.equal(media.snapshot(), 'sound')
    assert.equal(media.showLive(Buffer.from('not a picture').toString('base64')), false)
    media.showStill()
    media.showStalled()
    assert.deepEqual(shown, [null, null])
})

test('a view with content gets its background as a layer inside its border', () => {
    assert.equal(fillStyle({ padding: 4 }, 'text'), undefined)
    assert.equal(fillStyle({ backgroundColor: 'red' }, null), undefined)
    const fill = fillStyle({ backgroundColor: 'red', borderWidth: 2, borderRadius: 12, borderTopLeftRadius: 1, padding: 9 }, 'text')
    assert.deepEqual(fill, {
        position: 'absolute', left: 0, top: 0, right: 0, bottom: 0,
        backgroundColor: 'red', borderRadius: 10, borderTopLeftRadius: 0,
    })
})

test('a transform on Windows turns around the same point as on the other platforms', () => {
    const transform = [{ rotate: '90deg' }]
    assert.deepEqual(turnStyle({ transform }).transform, [
        { translateX: '50%' }, { translateY: '50%' }, ...transform, { translateX: '-50%' }, { translateY: '-50%' },
    ])
    assert.deepEqual(turnStyle({ transform, transformOrigin: 'bottom center' }).transform, [
        { translateX: '50%' }, { translateY: '100%' }, ...transform, { translateX: '-50%' }, { translateY: '-100%' },
    ])
    const plain = { padding: 4 }
    assert.equal(turnStyle(plain), plain)
})

test('an open list of skills takes the plain keys in the Windows message field', () => {
    const calls = []
    const steer = (key) => ['Enter', 'Tab', 'ArrowUp', 'ArrowDown', 'Escape'].includes(key) && !!calls.push(key)
    const field = (list, shortcut = 'Enter') =>
        composerKeys(shortcut, () => calls.push('send'), () => calls.push('escape'), list)
    const press = (keys, key, more) => keys.onKeyDown({ nativeEvent: { key, ...more } })
    const held = (keys, code) => keys.keyDownEvents.some((key) => key.code === code && !key.ctrlKey)

    const open = field(steer)
    for (const key of ['ArrowDown', 'ArrowUp', 'Tab', 'Enter', 'Escape']) {
        assert.ok(held(open, key), key)
        press(open, key)
    }
    assert.deepEqual(calls.splice(0), ['ArrowDown', 'ArrowUp', 'Tab', 'Enter', 'Escape'])
    press(open, 'Enter', { ctrlKey: true })
    press(open, 'Enter', { shiftKey: true })
    press(open, 'a')
    assert.deepEqual(calls.splice(0), ['send'])
    assert.ok(held(field(steer, 'Button'), 'Enter'))

    const shut = field()
    assert.ok(!held(shut, 'ArrowDown') && !held(shut, 'Tab') && held(shut, 'Enter'))
    press(shut, 'Enter')
    press(shut, 'Escape')
    assert.deepEqual(calls, ['send', 'escape'])
    assert.ok(!held(field(undefined, 'Button'), 'Enter'))
})

test('each native module the entry point asks for exists in the Windows host', () => {
    const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
    const wanted = new Set(
        ['../index.windows.js', '../src/bridge.windows.ts', '../src/deviceSettings.windows.ts', '../src/toolReturn.windows.ts',
            '../src/confirm.windows.ts', '../src/wheel.windows.ts', '../src/TextField.windows.tsx']
            .flatMap((path) => [...read(path).matchAll(/windowsModule(?:<[\s\S]*?>)?\('(\w+)'\)/g)].map((match) => match[1])),
    )
    const project = read('../windows/app/DroverHand/DroverHand.vcxproj')
    const sources = ['AppModule', 'DesktopModule', 'FileModules', 'MediaModule', 'NetworkModules']
    for (const name of sources) assert.ok(project.includes(`Include="${name}.cpp"`), name)
    const native = sources.map((name) => read(`../windows/app/DroverHand/${name}.cpp`)).join('\n')
    assert.ok(wanted.size >= 7, [...wanted].join())
    for (const name of wanted) assert.match(native, new RegExp(`REACT_MODULE\\(\\w+, L"${name}"\\)`))
})

test('each Windows source replaces a shared file with the same extension', () => {
    // Metro tries name.ts before name.windows.tsx, so a different extension silently loses.
    const folder = new URL('../src/', import.meta.url)
    for (const name of readdirSync(folder).filter((file) => /\.windows\.tsx?$/.test(file))) {
        const [stem, extension] = name.split('.windows')
        const other = extension === '.ts' ? '.tsx' : '.ts'
        assert.ok(!existsSync(new URL(stem + other, folder)), name)
    }
})

test('text that changes in a live region is said once, after it settles', () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    try {
        const said = []
        const { changed, gone } = announcer((text) => said.push(text))
        const [first, second, third] = [{}, {}, {}]
        changed(first, 'Saving')
        changed(first, ' Saved ')
        changed(second, 'Saved')
        changed(third, 'Removed before it was said')
        gone(third)
        mock.timers.tick(299)
        assert.deepEqual(said, [])
        mock.timers.tick(1)
        assert.deepEqual(said.splice(0), ['Saved'])
        for (let words = 1; words <= 40; words++) {
            changed(first, 'word '.repeat(words))
            mock.timers.tick(100)
        }
        assert.equal(said.length, 1)
        changed(first, '')
        mock.timers.tick(5000)
        assert.equal(said.length, 1)
    } finally {
        mock.timers.reset()
    }
    assert.equal(textOf(['Zoom ', 120, null, false, { props: { children: [' percent'] } }]), 'Zoom 120 percent')
})

test('a growing caption is read on from where it stopped', () => {
    assert.equal(added('', 'The trail'), 'The trail')
    assert.equal(added('The trail', 'The trail is closed'), 'is closed')
    assert.equal(added('The tra', 'The trail is closed'), 'trail is closed')
    assert.equal(added('The', 'Then'), 'Then')
    assert.equal(added('Saved', 'Saved'), '')
    assert.equal(added('Saving', 'Saved'), 'Saved')
})

test('small turns of a touchpad add up to whole lines', () => {
    const rest = { turn: 0, sideways: false }
    assert.equal(wheelLinesOf(rest, 120, false), 3)
    assert.deepEqual([15, 15, 15].map((turn) => wheelLinesOf(rest, turn, false)), [0, 0, 1])
    assert.equal(wheelLinesOf(rest, -36, false), 0)
    assert.equal(wheelLinesOf(rest, -4, false), -1)
    assert.equal(wheelLinesOf(rest, 39, false), 0)
    assert.equal(wheelLinesOf(rest, 39, true), 0)
})

test('the Windows sandbox keyboard sends keys that type nothing, and only its own chord leaves', () => {
    const calls = []
    const keys = screenKeys((key) => calls.push(key), () => calls.push('leave'))
    const press = (code, held) => keys.onKeyDown({ nativeEvent: { code, key: '?', ...held } })
    press('KeyC', { ctrlKey: true })
    press('Tab', { shiftKey: true })
    press('ArrowUp')
    assert.deepEqual(calls.map(terminalKey), ['\x03', '\x1b[Z', '\x1b[A'])
    assert.deepEqual(screenKey(calls[0]), { kind: 'key', keys: ['ctrl', 'c'] })
    calls.length = 0
    // Plain letters, AltGr characters and pasting stay with the field.
    press('KeyC')
    press('KeyQ', { ctrlKey: true, altKey: true })
    press('KeyV', { ctrlKey: true })
    assert.ok(!keys.keyDownEvents.some((key) => key.code === 'KeyV' && key.ctrlKey && !key.shiftKey))
    assert.deepEqual(calls, [])
    press('F12', { ctrlKey: true, shiftKey: true })
    assert.deepEqual(calls, ['leave'])
})
