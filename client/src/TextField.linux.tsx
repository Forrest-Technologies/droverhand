import React from 'react'
import { NativeEventEmitter, TextInput, type TextInputProps } from 'react-native'
import { gtkSelection } from './gtkOffsets'
import { windowsModule } from './windowsNative'

type Press = { field: number; key: string; ctrlKey: boolean; shiftKey: boolean; altKey: boolean; metaKey: boolean; repeat: boolean }

const native = windowsModule<{ holdKeys(field: number, keys: string[]): void }>('Drover')
const events = new NativeEventEmitter()

/**
 * A text field that gives some keys to the app, such as Enter to send.
 *
 * GTK lets the field act on a key before the app hears of it. While the field has focus,
 * the host therefore holds these keys back and reports them. It leaves them alone while an
 * input method is composing text.
 */
export function TextField({ keyDownEvents, onKeyDown, ...props }: TextInputProps & { ref?: React.Ref<React.ComponentRef<typeof TextInput>> }) {
    const [field, setField] = React.useState(0)
    // Only whether there is text. Some callers keep a secret out of the state.
    const [filled, setFilled] = React.useState(!!props.defaultValue)
    // GTK gives the placeholder the color of the text.
    const hint = !(props.value ?? filled) && props.placeholderTextColor
    // Selection can arrive before React renders the new controlled value.
    const text = React.useRef('')
    React.useLayoutEffect(() => {
        if (props.onSelectionChange && props.value !== undefined) text.current = props.value
    }, [props.value, props.onSelectionChange])
    const receive = React.useRef(onKeyDown)
    React.useLayoutEffect(() => { receive.current = onKeyDown })
    const held = (keyDownEvents ?? []).map((key) =>
        (key.ctrlKey ? 'Ctrl+' : '') + (key.altKey ? 'Alt+' : '') + (key.shiftKey ? 'Shift+' : '') + (key.metaKey ? 'Super+' : '') + key.code,
    ).join(' ')
    React.useEffect(() => {
        if (!field || !held) return
        const presses = events.addListener('droverKey', (value) => {
            const press = value as Press
            if (press.field !== field) return
            receive.current?.({ nativeEvent: press, preventDefault() {}, stopPropagation() {} })
        })
        native.holdKeys(field, held.split(' '))
        return () => {
            presses.remove()
            native.holdKeys(field, [])
        }
    }, [field, held])
    return (
        <TextInput
            // Without a role, Basalt marks the view around the field as decoration. GTK then hides both.
            role="group"
            {...props}
            style={hint ? [props.style, { color: hint }] : props.style}
            onSelectionChange={props.onSelectionChange && (event => {
                const { nativeEvent } = event
                props.onSelectionChange?.({ ...event, nativeEvent: {
                    ...nativeEvent, selection: gtkSelection(text.current, nativeEvent.selection),
                } })
            })}
            onChangeText={(value) => {
                if (props.onSelectionChange) text.current = value
                if (props.value === undefined) setFilled(!!value)
                props.onChangeText?.(value)
            }}
            onFocus={(event) => {
                setField(event.nativeEvent.target)
                props.onFocus?.(event)
            }}
            onBlur={(event) => {
                setField(0)
                props.onBlur?.(event)
            }}
        />
    )
}
