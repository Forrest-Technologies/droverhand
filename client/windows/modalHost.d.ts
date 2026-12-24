// React Native ships no types for the native part of a dialog.
declare module 'react-native/Libraries/Modal/RCTModalHostViewNativeComponent' {
    import type React from 'react'
    import type { ComponentType } from 'react'
    import type { ModalProps, View } from 'react-native'
    const Host: ComponentType<ModalProps & { ref?: React.Ref<View>; title?: string; hideTitleBar?: boolean; style?: object }>
    export default Host
}
