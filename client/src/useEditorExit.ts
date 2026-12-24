import React, { useEffect, useRef } from 'react'
import { Keyboard, Platform } from 'react-native'
import { guardBrowserExit } from './bridge'

export type Guard = React.RefObject<((leave: () => void) => void) | null>

// Hold the requested destination until the user answers. Nothing is saved by navigation.
export function useEditorExit(
    guard: Guard,
    dirty: boolean,
    busy: boolean,
    back: () => void,
    ask: () => void,
) {
    const destination = useRef<(() => void) | undefined>(undefined)
    function proceed(next?: () => void) {
        back()
        next?.()
    }
    function leave(next?: () => void) {
        if (busy) return
        if (!dirty) {
            proceed(next)
            return
        }
        // A field on Windows would not hear that it has the focus again when the person stays.
        if (Platform.OS !== 'windows') Keyboard.dismiss()
        destination.current = next
        ask()
    }
    React.useImperativeHandle(guard, () => leave)
    useEffect(() => (dirty ? guardBrowserExit() : undefined), [dirty])
    function discard() {
        const next = destination.current
        destination.current = undefined
        proceed(next)
    }
    return { leave, discard }
}
