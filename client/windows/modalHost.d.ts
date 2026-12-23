// React Native ships no types for the native part of a dialog.
declare module 'react-native/Libraries/Modal/RCTModalHostViewNativeComponent' {
    import type { ComponentType } from 'react'
    import type { ModalProps } from 'react-native'
    const Host: ComponentType<ModalProps & { title?: string; hideTitleBar?: boolean; style?: object }>
    export default Host
}
