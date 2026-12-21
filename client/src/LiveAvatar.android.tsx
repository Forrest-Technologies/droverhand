import React from 'react'
import { requireNativeComponent, type ViewProps } from 'react-native'
import type { LiveAvatarProps } from './LiveAvatar'

const DroverLiveAvatar = requireNativeComponent<ViewProps>('DroverLiveAvatar')

export function LiveAvatar({ style }: LiveAvatarProps) {
    return (
        <DroverLiveAvatar
            accessible
            accessibilityRole="image"
            accessibilityLabel="Live avatar"
            style={style}
        />
    )
}
