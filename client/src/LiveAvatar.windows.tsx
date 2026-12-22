import React, { useEffect, useState } from 'react'
import { Image, View } from 'react-native'
import type { LiveAvatarProps } from './LiveAvatar'
import { subscribeWindowsAvatar } from './windowsAvatar'

/** Draws the newest accepted picture. The previous one stays until its replacement has decoded. */
export function LiveAvatar({ style }: LiveAvatarProps) {
    const [picture, setPicture] = useState<string | null>(null)
    useEffect(() => subscribeWindowsAvatar(setPicture), [])
    return (
        <View style={style} accessible accessibilityRole="image" accessibilityLabel="Live avatar" pointerEvents="none">
            {picture && <Image source={{ uri: picture }} resizeMode="contain" style={{ width: '100%', height: '100%' }} />}
        </View>
    )
}
