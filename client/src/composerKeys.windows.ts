import type { TextInputProps } from 'react-native'
import { sendGesture, type SendShortcut } from './typing.ts'

const listKeys = ['Enter', 'Tab', 'ArrowUp', 'ArrowDown', 'Escape'].map((code) => ({ code }))

/** Handled keys never reach the field, so sending adds no line break. Windows consumes keys during text composition first. */
export function composerKeys(shortcut: SendShortcut, send: () => void, escape: () => void,
    steer?: (key: string) => boolean): TextInputProps {
    const modified = { code: 'Enter', ctrlKey: true }
    const keys = shortcut === 'Button' ? [] : shortcut === 'Enter' ? [{ code: 'Enter', ctrlKey: false }, modified] : [modified]
    return {
        // An open list takes the plain keys first, and Ctrl+Enter still sends.
        keyDownEvents: steer ? [...listKeys, ...keys.filter((key) => key.ctrlKey)] : keys,
        onKeyDown({ nativeEvent }) {
            const { ctrlKey, shiftKey, altKey, metaKey } = nativeEvent
            if (steer && !ctrlKey && !shiftKey && !altKey && !metaKey && steer(nativeEvent.key)) return
            if (nativeEvent.key === 'Escape') escape()
            else if (sendGesture(nativeEvent, shortcut) && !nativeEvent.repeat) send()
        },
    }
}
