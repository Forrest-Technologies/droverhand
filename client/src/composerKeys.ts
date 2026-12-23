import type { TextInputProps } from 'react-native'
import type { SendShortcut } from './typing'

/** Browsers and Apple devices report their own keys. Only the Windows field needs these props. */
export function composerKeys(_shortcut: SendShortcut, _send: () => void, _escape: () => void,
    _steer?: (key: string) => boolean): TextInputProps {
    return {}
}
