import React from 'react'
import { TextInput, codegenNativeCommands, type TextInputProps } from 'react-native'

type Field = React.ComponentRef<typeof TextInput>
type Commands = {
    setTextAndSelection: (field: Field, eventCount: number, text: string, start: number, end: number) => void
}

const commands = codegenNativeCommands<Commands>({ supportedCommands: ['setTextAndSelection'] })
// The native field ignores a change older than its last event, and leaving the field or pressing
// Enter counts as an event that React Native never learns about. A change from the app must win.
const latest = 0x7fffffff

/** A text field that also takes the app's changes after focus has left it. */
export function TextField({ ref, ...props }: TextInputProps & { ref?: React.Ref<Field> }) {
    const { value, selection } = props
    const field = React.useRef<Field>(null)
    const typed = React.useRef(value)
    const attach = React.useCallback((instance: Field | null) => {
        field.current = instance
        if (instance) instance.clear = () => commands.setTextAndSelection(instance, latest, '', 0, 0)
        if (typeof ref === 'function') ref(instance)
        else if (ref) ref.current = instance
    }, [ref])
    React.useLayoutEffect(() => {
        if (value === undefined || value === typed.current) return
        typed.current = value
        if (field.current) commands.setTextAndSelection(field.current, latest, value, selection?.start ?? -1, selection?.end ?? -1)
    }, [value, selection])
    return (
        <TextInput
            {...props}
            ref={attach}
            onChange={(event) => {
                typed.current = event.nativeEvent.text
                props.onChange?.(event)
            }}
        />
    )
}
