import React, { useLayoutEffect, useRef } from 'react'
import { View } from 'react-native'
import type { LiveAvatarProps } from './LiveAvatar'
import { avatarCanvas, type AvatarCanvas } from './call/avatarCanvas'
import { subscribeBrowserAvatar } from './call/browserAvatar'
import { useTheme } from './theme'

export function LiveAvatar({ style, onPicture }: LiveAvatarProps) {
    const c = useTheme()
    const canvas = useRef<AvatarCanvas>(null)
    useLayoutEffect(() => {
        if (!canvas.current) return
        const show = avatarCanvas(canvas.current, onPicture)
        const unsubscribe = subscribeBrowserAvatar(show)
        return () => {
            unsubscribe()
            show(null)
        }
    }, [onPicture])

    return (
        <View style={style} pointerEvents="none">
            {React.createElement('canvas', {
                ref: canvas,
                role: 'img',
                'aria-label': 'Live avatar',
                style: { width: '100%', height: '100%', objectFit: 'contain', backgroundColor: c.panel },
            })}
        </View>
    )
}
