import React from 'react'
import { NativeEventEmitter, type TextInputProps } from 'react-native'
import type { ScreenKeys } from './screenKeys'
import { heldKeys, keyOf, leaveKey } from './windowsKeys'
import { windowsModule } from './windowsNative'

const native = windowsModule<{ holdKeys(keys: readonly number[]): void }>('Drover')

export const leaveChord = 'Ctrl+Shift+F12'

/**
 * The Windows field acts on Ctrl+C, the arrows and other keys itself and never reports them. It also
 * reports its first change twice, and letters typed before it was cleared again. So while it has the
 * focus, the host takes the keys and the text. Only text composed by an input method uses the field.
 */
export function useScreenKeys({ send, text, leave }: ScreenKeys): TextInputProps {
    const [focused, focus] = React.useState(false)
    const pressed = React.useEffectEvent((key: number) => key === leaveKey ? leave() : send(keyOf(key)))
    const typed = React.useEffectEvent((value: string) => text(value.replace(/\r\n?/g, '\n')))
    React.useEffect(() => {
        if (!focused) return
        const events = new NativeEventEmitter()
        const subs = [
            events.addListener('droverKey', (key) => pressed(key as number)),
            events.addListener('droverText', (value) => typed(value as string)),
        ]
        native.holdKeys(heldKeys)
        return () => {
            native.holdKeys([])
            for (const sub of subs) sub.remove()
        }
    }, [focused])
    return { onFocus: () => focus(true), onBlur: () => focus(false) }
}
