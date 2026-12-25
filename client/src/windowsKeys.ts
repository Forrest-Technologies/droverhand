import type { Key } from './sandboxKeys.ts'

// The host names a key by its Windows number plus these.
const shift = 0x100
const ctrl = 0x200
const alt = 0x400
/** The number is a character and no key. Only the keyboard layout knows where punctuation is. */
const character = 0x800
/** The key was already down. */
const repeat = 0x1000

const named: Record<string, number> = {
    Backspace: 0x08, Tab: 0x09, Enter: 0x0d, Escape: 0x1b, PageUp: 0x21, PageDown: 0x22, End: 0x23, Home: 0x24,
    ArrowLeft: 0x25, ArrowUp: 0x26, ArrowRight: 0x27, ArrowDown: 0x28, Insert: 0x2d, Delete: 0x2e,
    ...Object.fromEntries(Array.from({ length: 12 }, (_, index) => ['F' + (index + 1), 0x70 + index])),
}
const names = new Map(Object.entries(named).map(([name, code]) => [code, name]))
const characters = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 '].map((character) => character.charCodeAt(0))

function list(codes: number[], held: number[]) {
    return codes.flatMap((code) => held.map((keys) => code + keys))
}

/** Windows opens Task Manager with Ctrl+Shift+Escape, so that never reaches an app. */
export const leaveKey = named.F12 + ctrl + shift

const [f, g] = ['F', 'G'].map((letter) => letter.charCodeAt(0))
/** The keys of the find commands, which work anywhere in the window. */
export const findKeys = [f + ctrl, f + ctrl + shift, named.F3, named.F3 + shift, g + ctrl, g + ctrl + shift]
export const escapeKey = named.Escape

// Ctrl+Alt with a letter types a character on many keyboards. The host answers Ctrl+V with the
// text of the clipboard, and Ctrl+0 sets the zoom of the app. What Windows makes of Alt or Ctrl with
// punctuation, such as Ctrl+\, the host sends as a character.
export const heldKeys = [
    ...list([...names.keys()], [0, shift, ctrl, alt, ctrl + shift, ctrl + alt, alt + shift, ctrl + alt + shift]),
    ...list(characters, [ctrl, alt]),
    ...list(characters.filter((code) => code >= 0x41), [ctrl + shift]),
].filter((key) => key !== '0'.charCodeAt(0) + ctrl && key !== 'V'.charCodeAt(0) + ctrl)

/** The host's number for a key that a field gives to the app. */
export function claimOf(key: { code: string; ctrlKey?: boolean; altKey?: boolean; shiftKey?: boolean }) {
    return named[key.code] + (key.ctrlKey ? ctrl : 0) + (key.altKey ? alt : 0) + (key.shiftKey ? shift : 0)
}

export function pressOf(claimed: number) {
    return { ...keyOf(claimed), metaKey: false, repeat: !!(claimed & repeat) }
}

export function keyOf(held: number): Key {
    const code = held & 0xff
    return {
        key: held & character ? String.fromCharCode(code) : names.get(code) ?? String.fromCharCode(code).toLowerCase(),
        ctrlKey: !!(held & ctrl), altKey: !!(held & alt), shiftKey: !!(held & shift),
    }
}
