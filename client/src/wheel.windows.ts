import { NativeEventEmitter } from 'react-native'
import type { WheelTurn } from './wheel'
import { windowsModule } from './windowsNative'

const native = windowsModule<{ holdWheel(hold: boolean): void }>('Drover')

/** React Native for Windows scrolls its own lists and tells no view about the wheel, so the host does. */
export function watchWheel(receive: (wheel: WheelTurn) => void) {
    const sub = new NativeEventEmitter().addListener('droverWheel', (wheel) => receive(wheel as WheelTurn))
    return () => sub.remove()
}

/** While held, the wheel scrolls nothing in the app. */
export function holdWheel(hold: boolean) {
    native.holdWheel(hold)
}
