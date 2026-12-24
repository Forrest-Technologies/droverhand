import test, { mock } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { createWindowsFileOperations, createWindowsFolderChoice } from '../src/windowsFiles.ts'
import { composerKeys } from '../src/composerKeys.windows.ts'
import { fillStyle, partStyle, turnStyle } from '../src/windowsFill.ts'
import { windowsMedia } from '../src/windowsMedia.ts'
import { added, announcer, textOf } from '../src/windowsLive.ts'
import { terminalKey, screenKey } from '../src/sandboxKeys.ts'
import { claimOf, escapeKey, findKeys, heldKeys, keyOf, leaveKey, pressOf } from '../src/windowsKeys.ts'
import { findCommand } from '../src/findShortcuts.ts'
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

test('only the Markdown files of a chosen Windows folder are read, by their place in the list', async () => {
    const texts = { 0: 'Trail notes', 1: '\u00e9' }
    const read = []
    const choose = createWindowsFolderChoice({
        pickPages: async () => ({ paths: ['Notes/index.md', 'Notes/trails/North.MD', 'Notes/broken.md'], others: 2, closed: 1 }),
        async readPage(place) {
            read.push(place)
            return Buffer.from(place === 2 ? [0xff] : texts[place]).toString('base64')
        },
    })
    assert.deepEqual(await choose(), {
        files: [{ path: 'index.md', text: 'Trail notes' }, { path: 'trails/North.MD', text: '\u00e9' }], others: 3, closed: 1,
    })
    assert.deepEqual(read, [0, 1, 2])
    assert.equal(await createWindowsFolderChoice({ pickPages: async () => null })(), null)
})

test('each find key that Windows takes means a find command', () => {
    assert.deepEqual(findKeys.map((key) => findCommand(keyOf(key), true)), ['find', 'global', 'next', 'previous', 'next', 'previous'])
    assert.equal(keyOf(escapeKey).key, 'Escape')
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

test('a part of a text gets its own opacity only when it has a background or a line', () => {
    assert.equal(partStyle(undefined), undefined)
    assert.deepEqual(partStyle({ fontWeight: '700' }), { fontWeight: '700' })
    assert.deepEqual(partStyle({ textDecorationLine: 'line-through' }), { textDecorationLine: 'line-through', opacity: 1 })
    assert.deepEqual(partStyle({ backgroundColor: 'red', opacity: 0.5 }), { backgroundColor: 'red', opacity: 0.5 })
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

test('the Windows message field gives the host only the keys that send', () => {
    const [ctrl, repeat] = [0x200, 0x1000]
    const calls = []
    const field = (shortcut) => composerKeys(shortcut, () => calls.push('send'), () => calls.push('escape'))
    const claimed = (shortcut) => field(shortcut).keyDownEvents.map(claimOf)
    assert.deepEqual(claimed('Enter'), [0x0d, 0x0d + ctrl])
    assert.deepEqual(claimed('Plain'), [0x0d])
    assert.deepEqual(claimed('Modified'), [0x0d + ctrl])
    assert.deepEqual(claimed('Button'), [])
    for (const shortcut of ['Enter', 'Plain', 'Modified']) {
        for (const key of claimed(shortcut)) {
            field(shortcut).onKeyDown({ nativeEvent: pressOf(key) })
            assert.deepEqual(calls.splice(0), ['send'])
            field(shortcut).onKeyDown({ nativeEvent: pressOf(key + repeat) })
            assert.deepEqual(calls, [], 'a key that stays down sends once')
        }
    }
    const list = composerKeys('Plain', () => {}, () => {}, () => true)
    assert.deepEqual(list.keyDownEvents.map(claimOf), [0x0d, 0x09, 0x26, 0x28, 0x1b])
})

test('each native module the entry point asks for exists in the Windows host', () => {
    const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
    const wanted = new Set(
        ['../index.windows.js', '../src/bridge.windows.ts', '../src/deviceSettings.windows.ts', '../src/toolReturn.windows.ts',
            '../src/confirm.windows.ts', '../src/wheel.windows.ts', '../src/screenKeys.windows.ts',
            '../src/TextField.windows.tsx', '../src/findPlatform.windows.ts', '../src/knowledgeFolder.windows.ts']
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

test('the Windows sandbox keyboard takes keys that type nothing, and only its own chord leaves', () => {
    const [shift, ctrl, alt] = [0x100, 0x200, 0x400]
    const letter = (name) => name.charCodeAt(0)
    const pressed = [letter('C') + ctrl, 0x09 + shift, 0x26].map((key) => {
        assert.ok(heldKeys.includes(key), key.toString(16))
        return keyOf(key)
    })
    assert.deepEqual(pressed.map(terminalKey), ['\x03', '\x1b[Z', '\x1b[A'])
    assert.deepEqual(screenKey(pressed[0]), { kind: 'key', keys: ['ctrl', 'c'] })
    assert.deepEqual([0x25, 0x24, 0x2e, 0x0d, 0x7b].map((key) => keyOf(key).key), ['ArrowLeft', 'Home', 'Delete', 'Enter', 'F12'])
    // Punctuation is where the keyboard layout puts it, so it arrives as a character. A full stop has the number of Delete.
    const character = 0x800
    const written = (text, held) => keyOf(text.charCodeAt(0) + character + held)
    assert.deepEqual([written('\\', ctrl), written(']', ctrl), written('[', ctrl), written('@', ctrl), written('.', alt), written('B', alt)]
        .map(terminalKey), ['\x1c', '\x1d', '\x1b', '\0', '\x1b.', '\x1bB'])
    assert.equal(terminalKey(keyOf(0x25 + ctrl + alt)), '\x1b\x1b[D')
    // With Shift these are characters too, and Ctrl+Shift+6 is Ctrl+^.
    assert.ok(!heldKeys.includes(letter('6') + ctrl + shift))
    // Plain letters and AltGr characters are text. Ctrl+V pastes, and Ctrl+0 sets the zoom of the app.
    for (const key of [letter('C'), letter('Q') + ctrl + alt, letter('V') + ctrl, letter('0') + ctrl]) {
        assert.ok(!heldKeys.includes(key), key.toString(16))
    }
    assert.ok(heldKeys.includes(leaveKey))
    assert.deepEqual(keyOf(leaveKey), { key: 'F12', ctrlKey: true, altKey: false, shiftKey: true })
})
