import type { ComponentRef } from 'react'
import type { TextInput } from 'react-native'
import type { Selection } from './composerReferences'

/** Only Android needs to subscribe to the host's text watcher. */
export function watchReplacement(_node: ComponentRef<typeof TextInput>, _replace: (range: Selection) => void): (() => void) | undefined {
    return undefined
}
