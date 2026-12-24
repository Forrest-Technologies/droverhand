// Props of client/src/TextField.linux.tsx that React Native's own field does not have.
import 'react-native'

type HostKeyEvent = {
    nativeEvent: { key: string; repeat?: boolean; shiftKey?: boolean; ctrlKey?: boolean; altKey?: boolean; metaKey?: boolean }
    preventDefault(): void
    stopPropagation(): void
}

declare module 'react-native' {
    interface TextInputProps {
        /** Keys the app handles itself. The field does not act on them. */
        keyDownEvents?: readonly { code: string; ctrlKey?: boolean; shiftKey?: boolean; altKey?: boolean; metaKey?: boolean }[]
        onKeyDown?: ((event: HostKeyEvent) => void) | undefined
    }
}
