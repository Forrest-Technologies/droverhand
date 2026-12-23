import type { TextInputProps } from 'react-native'
import type { Key } from './sandboxKeys'

/** The keys that leave a field which sends all the others to a sandbox. */
export const leaveChord = 'Ctrl+Shift+Escape'

export type ScreenKeys = { send: (key: Key) => void; text: (value: string) => void; leave: () => void }

/** Browsers report every key around the field. Only the Windows field needs these props. */
export function useScreenKeys(_keys: ScreenKeys): TextInputProps | undefined {
    return undefined
}
