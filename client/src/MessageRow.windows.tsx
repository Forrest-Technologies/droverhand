import React from 'react'
import { View, type ViewProps } from 'react-native'

type Props = ViewProps & {
    ref?: React.Ref<React.ComponentRef<typeof View>>
    /** Shows the actions only while a mouse or the focus is on the message. */
    quiet?: boolean
}

const Shown = React.createContext(true)

// A finger points at nothing, so after a touch every message shows its actions until a mouse is used.
let touched = false
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
}

function press(event: { nativeEvent: { pointerType?: string } }) {
    const next = event.nativeEvent.pointerType === 'touch'
    if (next === touched) return
    touched = next
    for (const listener of listeners) listener()
}

export function MessageRow({ quiet, ...props }: Props) {
    const [over, point] = React.useState(false)
    const [focused, focus] = React.useState(false)
    const touch = React.useSyncExternalStore(subscribe, () => touched)
    // A collapsed view is part of its parent, so it would never hear the mouse.
    return (
        <Shown.Provider value={!quiet || over || focused || touch}>
            <View
                {...props}
                collapsable={false}
                {...{ onMouseEnter: () => point(true), onMouseLeave: () => point(false) }}
                onPointerDown={press}
                onFocus={() => focus(true)}
                onBlur={() => focus(false)}
            />
        </Shown.Provider>
    )
}

export function MessageActions({ quiet: _quiet, style, ...props }: Props) {
    const shown = React.useContext(Shown)
    // A collapsed view would be made again as it appears, and its buttons would lose the focus. A
    // hidden button can't be pressed, because a finger would hit it unseen.
    return <View {...props} collapsable={false} pointerEvents={shown ? 'auto' : 'none'} style={[style, { opacity: shown ? 1 : 0 }]} />
}
