import React from 'react'
import { Platform } from 'react-native'

/** `missing` is a page that is linked to and not written yet. */
export type FollowedLink = { press: () => void; missing?: boolean }

/** Follows a link to a knowledge page. Undefined for a target that no screen here opens. */
export const PageLinks = React.createContext<((target: string) => FollowedLink | undefined) | undefined>(undefined)

/** Makes words inside a text a link that works with a pointer and with the keyboard. */
export function linkProps({ press, missing }: FollowedLink, words: string) {
    return {
        role: 'link' as const,
        accessibilityLabel: missing ? words + ', no page yet' : undefined,
        onPress: press,
        ...(Platform.OS === 'web' ? {
            tabIndex: 0 as const,
            onKeyDown: (event: { nativeEvent: { key: string } }) => {
                if (event.nativeEvent.key === 'Enter') press()
            },
        } : {}),
    }
}
