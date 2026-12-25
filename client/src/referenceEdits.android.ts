import { DeviceEventEmitter, NativeModules, findNodeHandle, type TextInput } from 'react-native'
import type { ComponentRef } from 'react'
import type { Selection } from './composerReferences'

/** Use the replaced range even when Android collapses the selection before pasting. */
export function watchReplacement(node: ComponentRef<typeof TextInput>, replace: (range: Selection) => void) {
    const tag = findNodeHandle(node)
    if (!tag) return
    const listener = DeviceEventEmitter.addListener('referenceReplaced', (range: Selection & { target: number }) => {
        if (range.target === tag) replace(range)
    })
    NativeModules.Drover?.watchReferenceInput?.(tag)
    return () => listener.remove()
}
