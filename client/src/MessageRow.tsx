import React from 'react'
import { Platform, View, type ViewProps } from 'react-native'

type Props = ViewProps & {
    ref?: React.Ref<React.ComponentRef<typeof View>>
    /** Shows the actions only while a mouse or the focus is on the message. */
    quiet?: boolean
}

function mark(dataSet: object) {
    return Platform.OS === 'web' ? { dataSet } : undefined
}

// The style sheet in browser/build.mjs hides the actions of a quiet message in a browser.
export function MessageRow({ quiet, ...props }: Props) {
    return <View {...props} {...(quiet && mark({ message: 'row' }))} />
}

export function MessageActions({ quiet, ...props }: Props) {
    return <View {...props} {...(quiet && mark({ actions: 'message' }))} />
}
