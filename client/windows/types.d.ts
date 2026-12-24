// React Native 0.85's published types omit members that the Windows host provides:
// keyboard events come from react-native-windows, and abort reasons from windowsRuntime.ts.
import 'react-native'

type HostKeyEvent = {
    nativeEvent: { key: string; code?: string; repeat?: boolean; shiftKey?: boolean; ctrlKey?: boolean; altKey?: boolean; metaKey?: boolean }
    preventDefault(): void
    stopPropagation(): void
}

declare module 'react-native' {
    namespace Modal {
        const Context: import('react').ComponentType<import('react').PropsWithChildren>
    }
    namespace ScrollView {
        const Context: import('react').Context<unknown>
    }
    interface ViewProps {
        onKeyDown?: ((event: HostKeyEvent) => void) | undefined
        onKeyDownCapture?: ((event: HostKeyEvent) => void) | undefined
        onFocusCapture?: ((event: any) => void) | undefined
        onAuxClick?: ((event: { nativeEvent: { button: number } }) => void) | undefined
    }
    interface TextInputProps {
        /** Keys the app handles itself. The field does not act on them. */
        keyDownEvents?: readonly { code: string; ctrlKey?: boolean; shiftKey?: boolean; altKey?: boolean; metaKey?: boolean }[]
    }
    interface PressableProps {
        onKeyDown?: ((event: HostKeyEvent) => void) | undefined
    }
}

declare global {
    interface AbortSignal {
        readonly reason: unknown
        throwIfAborted(): void
    }
    namespace AbortSignal {
        function timeout(ms: number): AbortSignal
    }
    interface AbortController {
        abort(reason?: unknown): void
    }
}
