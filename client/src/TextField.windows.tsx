import React from 'react'
import { TextInput, codegenNativeCommands, type TextInputProps } from 'react-native'

type Field = React.ComponentRef<typeof TextInput>
type Commands = {
    setTextAndSelection: (field: Field, eventCount: number, text: string, start: number, end: number) => void
}

const commands = codegenNativeCommands<Commands>({ supportedCommands: ['setTextAndSelection'] })
// Windows ends each typed line with a carriage return.
const lines = (text: string) => text.replace(/\r\n?/g, '\n')

/**
 * A text field that also takes the app's changes after focus has left it.
 *
 * The native field ignores a change that is older than its last event. Leaving the field and
 * pressing Enter are such events, but React Native counts only typing.
 */
export function TextField({ ref, ...props }: TextInputProps & { ref?: React.Ref<Field> }) {
    const { value, selection } = props
    const field = React.useRef<Field>(null)
    const events = React.useRef(0)
    // What the field should hold: the last text typed, as Windows wrote it, or the last text from the app.
    const text = React.useRef(value ?? props.defaultValue ?? '')
    const write = React.useCallback((next: string, start = -1, end = -1) => {
        text.current = next
        if (field.current) commands.setTextAndSelection(field.current, events.current, next, start, end)
    }, [])
    const attach = React.useCallback((instance: Field | null) => {
        field.current = instance
        if (instance) instance.clear = () => write('', 0, 0)
        if (typeof ref === 'function') ref(instance)
        else if (ref) ref.current = instance
    }, [ref, write])
    React.useLayoutEffect(() => {
        if (value !== undefined && lines(value) !== lines(text.current)) write(value, selection?.start, selection?.end)
    }, [value, selection, write])
    function count(event: { nativeEvent: object }) {
        const { eventCount } = event.nativeEvent as { eventCount?: number }
        events.current = Math.max(events.current, eventCount ?? 0)
    }
    // The app changed the text before it heard of this event, so the field ignored that change.
    function settle(event: { nativeEvent: { text: string } }) {
        count(event)
        if (lines(event.nativeEvent.text) !== lines(text.current)) write(text.current)
    }
    return (
        <TextInput
            {...props}
            // Other line endings would look like a change, and rewriting the field moves the cursor.
            value={value !== undefined && lines(value) === lines(text.current) ? text.current : value}
            ref={attach}
            onChange={(event) => {
                count(event)
                text.current = event.nativeEvent.text
                props.onChange?.(event)
            }}
            onChangeText={(next) => props.onChangeText?.(lines(next))}
            onSubmitEditing={(event) => {
                settle(event)
                props.onSubmitEditing?.(event)
            }}
            onEndEditing={(event) => {
                settle(event)
                props.onEndEditing?.(event)
            }}
        />
    )
}
