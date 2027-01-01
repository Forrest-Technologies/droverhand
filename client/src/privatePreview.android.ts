import { NativeModules } from 'react-native'

export function protectPrivatePreview() {
    const host = NativeModules.Drover
    host.setPrivateInputVisible(true)
    return () => host.setPrivateInputVisible(false)
}
