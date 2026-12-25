import React from 'react'
import { NativeEventEmitter, StyleSheet, TextInput, codegenNativeCommands, useWindowDimensions, type TextInputProps } from 'react-native'
import { claimOf, pressOf } from './windowsKeys'
import { windowsModule } from './windowsNative'

type Field = React.ComponentRef<typeof TextInput>
type Commands = {
    setTextAndSelection: (field: Field, eventCount: number, text: string | null, start: number, end: number) => void
}

const commands = codegenNativeCommands<Commands>({ supportedCommands: ['setTextAndSelection'] })
const native = windowsModule<{ architecture(): string; claimKeys(keys: readonly number[]): void }>('Drover')
// On ARM64 the native field measures its text as zero high, so a single line starts at the middle.
const unmeasured = native.architecture() === 'ARM64'
// The height of a line of the Windows typeface, as a share of its size.
const lineShare = 1.33
// Windows ends each typed line with a carriage return, or with a vertical tab after Shift+Enter.
const lines = (text: string) => text.replace(/\r\n?|\v/g, '\n')

/**
 * A text field that also takes the app's changes after focus has left it.
 *
 * The native field ignores a change that is older than its last event. Leaving the field and
 * pressing Enter are such events, but React Native counts only typing.
 *
 * It also acts on Enter and the arrows without reporting them. While it has the focus, the host
 * therefore takes the keys in keyDownEvents from it and reports them.
 */
export function TextField({ ref, keyDownEvents, ...props }: TextInputProps & { ref?: React.Ref<Field> }) {
    const { value, selection } = props
    const { fontScale } = useWindowDimensions()
    const { borderWidth, fontSize = 14 } = StyleSheet.flatten(props.style) ?? {}
    const field = React.useRef<Field>(null)
    const events = React.useRef(0)
    const [typed, setTyped] = React.useState(0)
    // What the field should hold: the last text typed, as Windows wrote it, or the last text from the app.
    const text = React.useRef(value ?? props.defaultValue ?? '')
    const write = React.useCallback((next: string, start = -1, end = -1) => {
        text.current = next
        if (field.current) commands.setTextAndSelection(field.current, events.current, next, start, end)
    }, [])
    const attach = React.useCallback((instance: Field | null) => {
        field.current = instance
        if (instance) {
            instance.clear = () => write('', 0, 0)
            instance.setSelection = (start, end) => commands.setTextAndSelection(instance, events.current, null, start, end)
            Object.assign(instance, { select: () => instance.setSelection(0, text.current.length) })
        }
        if (typeof ref === 'function') ref(instance)
        else if (ref) ref.current = instance
    }, [ref, write])
    React.useLayoutEffect(() => {
        if (value !== undefined && lines(value) !== lines(text.current)) write(value, selection?.start, selection?.end)
        // Typing runs this again, so text that the app refuses does not come back later.
    }, [value, selection, typed, write])
    const [focused, focus] = React.useState(false)
    const claims = focused && !!keyDownEvents
    const claimed = (keyDownEvents ?? []).map(claimOf).join(' ')
    const pressed = React.useEffectEvent((key: number) =>
        props.onKeyDown?.({ nativeEvent: pressOf(key), preventDefault() {}, stopPropagation() {} }))
    React.useEffect(() => {
        if (!claims) return
        const presses = new NativeEventEmitter().addListener('droverKey', (key) => pressed(key as number))
        return () => {
            native.claimKeys([])
            presses.remove()
        }
    }, [claims])
    // A new set replaces the old one, so no key reaches the field between them.
    React.useEffect(() => {
        if (claims) native.claimKeys(claimed ? claimed.split(' ').map(Number) : [])
    }, [claims, claimed])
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
            // A field without a border sits in a container that shows the focus.
            {...{ enableFocusRing: borderWidth !== 0 }}
            // Space for one line below the text brings it back to the middle.
            style={[props.style, unmeasured && !props.multiline
                && { paddingVertical: 0, paddingTop: 0, paddingBottom: Math.round(fontSize * fontScale * lineShare) }]}
            onChange={(event) => {
                count(event)
                text.current = event.nativeEvent.text
                setTyped(events.current)
                props.onChange?.({ ...event, nativeEvent: { ...event.nativeEvent, text: lines(event.nativeEvent.text) } })
            }}
            onChangeText={(next) => props.onChangeText?.(lines(next))}
            // Windows names the Escape key by its control character.
            onKeyPress={props.onKeyPress && ((event) => props.onKeyPress?.(event.nativeEvent.key === '\u001b'
                ? { ...event, nativeEvent: { ...event.nativeEvent, key: 'Escape' } } : event))}
            onFocus={(event) => {
                focus(true)
                props.onFocus?.(event)
            }}
            onBlur={(event) => {
                focus(false)
                props.onBlur?.(event)
            }}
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
