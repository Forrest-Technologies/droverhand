import type { TextInputProps } from 'react-native'
import { sendGesture, type SendShortcut } from './typing.ts'

const listKeys = ['Enter', 'Tab', 'ArrowUp', 'ArrowDown', 'Escape'].map((code) => ({ code }))

/** Handled keys never reach the field, so sending adds no line break. The field starts a new line for every other Enter. */
export function composerKeys(shortcut: SendShortcut, send: () => void, escape: () => void,
    steer?: (key: string) => boolean): TextInputProps {
    const keys = [{ code: 'Enter', ctrlKey: false }, { code: 'Enter', ctrlKey: true }]
        .filter(({ code, ctrlKey }) => sendGesture({ key: code, ctrlKey }, shortcut))
    return {
        // An open list takes the plain keys first, and Ctrl+Enter keeps its meaning.
        keyDownEvents: steer ? [...listKeys, ...keys.filter((key) => key.ctrlKey)] : keys,
        onKeyDown({ nativeEvent }) {
            const { ctrlKey, shiftKey, altKey, metaKey } = nativeEvent
            if (steer && !ctrlKey && !shiftKey && !altKey && !metaKey && steer(nativeEvent.key)) return
            if (nativeEvent.key === 'Escape') escape()
            else if (sendGesture(nativeEvent, shortcut) && !nativeEvent.repeat) send()
        },
    }
}
