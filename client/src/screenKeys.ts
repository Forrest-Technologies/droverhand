import type { TextInputProps } from 'react-native'
import type { Key } from './sandboxKeys'

/** The keys that leave a field which sends all the others to a sandbox. */
export const leaveChord = 'Ctrl+Shift+Escape'

/** Browsers report every key around the field. Only the Windows field needs these props. */
export function screenKeys(_send: (key: Key) => void, _leave: () => void): TextInputProps | undefined {
    return undefined
}
