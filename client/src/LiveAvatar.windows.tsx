import React, { useEffect, useState } from 'react'
import { Image, View } from 'react-native'
import type { LiveAvatarProps } from './LiveAvatar'
import { subscribeWindowsAvatar, type AvatarPicture } from './windowsAvatar'

/** Draws the newest accepted picture. The previous one stays until its replacement has decoded. */
export function LiveAvatar({ style }: LiveAvatarProps) {
    const [picture, setPicture] = useState<AvatarPicture | null>(null)
    useEffect(() => subscribeWindowsAvatar(setPicture), [])
    return (
        <View style={style} accessible accessibilityRole="image" accessibilityLabel="Live avatar" pointerEvents="none">
            {/* The native image keeps the size of its first picture, so another size needs a new one. */}
            {picture && <Image key={picture.size} source={{ uri: picture.uri }} resizeMode="contain" style={{ width: '100%', height: '100%' }} />}
        </View>
    )
}
