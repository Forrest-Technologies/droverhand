import type { TextInputProps } from 'react-native'
import { sendGesture, type SendShortcut } from './typing'

/** Handled keys never reach the field, so sending adds no line break. Windows consumes keys during text composition first. */
export function composerKeys(shortcut: SendShortcut, send: () => void, escape: () => void): TextInputProps {
    const modified = { code: 'Enter', ctrlKey: true }
    const keys = shortcut === 'Button' ? [] : shortcut === 'Enter' ? [{ code: 'Enter' }, modified] : [modified]
    return {
        keyDownEvents: keys,
        onKeyDown({ nativeEvent }) {
            if (nativeEvent.key === 'Escape') escape()
            else if (sendGesture(nativeEvent, shortcut) && !nativeEvent.repeat) send()
        },
    }
}
