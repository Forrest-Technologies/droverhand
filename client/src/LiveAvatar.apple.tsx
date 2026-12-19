import React from 'react'
import { requireNativeComponent, type StyleProp, type ViewStyle } from 'react-native'

type NativeAvatarProps = {
    style?: StyleProp<ViewStyle>
}

const DroverAvatarView = requireNativeComponent<NativeAvatarProps>('DroverAvatarView')

/** Native live-face surface. The Apple media ports write the latest decoded picture here. */
export function LiveAvatar({ style }: { style?: StyleProp<ViewStyle> }) {
    return <DroverAvatarView style={style} />
}
