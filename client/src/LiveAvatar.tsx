import type { StyleProp, ViewStyle } from 'react-native'
import type { PictureState } from './call/avatarCanvas'

export type LiveAvatarProps = {
    style?: StyleProp<ViewStyle>
    // Native hosts report decoded pictures through callStatus.
    onPicture: (state: PictureState) => void
}

// The portrait stays visible on hosts without a native frame surface.
export function LiveAvatar(_props: LiveAvatarProps) {
    return null
}
