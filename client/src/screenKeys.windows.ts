import type { TextInputProps } from 'react-native'
import type { Key } from './sandboxKeys.ts'

/** Windows opens Task Manager with Ctrl+Shift+Escape, so that never reaches an app. */
export const leaveChord = 'Ctrl+Shift+F12'

type Held = { ctrlKey?: boolean; altKey?: boolean; shiftKey?: boolean }
type Listed = Held & { code: string }

const letters = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'].map((letter) => 'Key' + letter)
const digits = [...'0123456789'].map((digit) => 'Digit' + digit)
const named = [
    'Escape', 'Enter', 'Tab', 'Backspace', 'Delete', 'Insert', 'Home', 'End', 'PageUp', 'PageDown',
    'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown',
    ...Array.from({ length: 12 }, (_, index) => 'F' + (index + 1)),
]
const ctrl: Held = { ctrlKey: true }
const alt: Held = { altKey: true }
const shift: Held = { shiftKey: true }

function list(codes: string[], held: Held[]): Listed[] {
    return codes.flatMap((code) => held.map((keys) => ({ code, ...keys })))
}

// The field matches the modifiers exactly. Ctrl+Alt with a letter types a character on many keyboards,
// and Ctrl+V pastes into the field, which then sends the text. Ctrl+0 sets the zoom of the app.
const taken = [
    ...list(named, [{}, shift, ctrl, alt, { ...ctrl, ...shift }]),
    ...list([...letters, ...digits, 'Space'], [ctrl, alt, { ...ctrl, ...shift }]),
].filter((key) => !['KeyV', 'Digit0'].includes(key.code) || !key.ctrlKey || key.shiftKey)

function nameOf(code: string) {
    if (code === 'Space') return ' '
    return code.replace(/^(Key|Digit)/, '').replace(/^[A-Z]$/, (letter) => letter.toLowerCase())
}

/** Typed text arrives as text. These are the keys that type nothing. */
export function screenKeys(send: (key: Key) => void, leave: () => void): TextInputProps {
    return {
        keyDownEvents: taken,
        onKeyDown({ nativeEvent: { code = '', ctrlKey = false, altKey = false, shiftKey = false } }) {
            if (!taken.some((key) => key.code === code && !!key.ctrlKey === ctrlKey && !!key.altKey === altKey
                && !!key.shiftKey === shiftKey)) return
            if (code === 'F12' && ctrlKey && shiftKey) leave()
            else send({ key: nameOf(code), ctrlKey, altKey, shiftKey })
        },
    }
}
