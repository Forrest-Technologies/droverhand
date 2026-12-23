import React, { useRef, useState } from 'react'
import { Platform, type TextInput, View } from 'react-native'
import { movesFocus } from './Feedback'
import { cardLayout, editor, useTheme } from './theme'
import { Button, s, T } from './ui'
import { TextField } from './TextField'
import type { Key } from './sandboxKeys'
import { useScreenKeys } from './screenKeys'

export type KeyboardRef = React.ComponentRef<typeof TextInput>

const extra = ['Escape', 'Tab', 'ArrowLeft', 'ArrowUp', 'ArrowDown', 'ArrowRight', 'Enter', 'Backspace', 'Delete']
const names: Record<string, string> = {
    ArrowLeft: '←', ArrowRight: '→', ArrowUp: '↑', ArrowDown: '↓', Escape: 'Esc',
}

// The field only receives keyboard events. Display and echo belong to the sandbox.
export function SandboxKeyboard({ field, label, send, text, leave, terminal }: {
    field: React.RefObject<KeyboardRef | null>
    label: string
    send: (key: Key) => void
    text: (value: string) => void
    leave: () => void
    terminal?: boolean
}) {
    const c = useTheme()
    const [ctrl, control] = useState(false)
    const [alt, alternate] = useState(false)
    const [more, expand] = useState(false)
    const [error, report] = useState('')
    const active = useRef(true)
    const releasing = useRef(false)
    React.useLayoutEffect(() => {
        active.current = true
        if (movesFocus) field.current?.focus()
        return () => { active.current = false }
    }, [field])
    function key(event: Key) {
        if (['Control', 'Alt', 'Shift', 'Meta', 'CapsLock'].includes(event.key)) return
        send({ ...event, ctrlKey: ctrl || event.ctrlKey, altKey: alt || event.altKey })
        control(false)
        alternate(false)
    }
    const web = Platform.OS === 'web' ? {
        onKeyDownCapture(event: { nativeEvent: Key; preventDefault(): void; stopPropagation(): void }) {
            if (['Process', 'Dead', 'Unidentified'].includes(event.nativeEvent.key)) return
            event.preventDefault()
            event.stopPropagation()
            const { key: name, ctrlKey, altKey, shiftKey, metaKey } = event.nativeEvent
            if (name === 'Escape' && ctrlKey && shiftKey) {
                releasing.current = true
                return
            }
            key({ key: name, ctrlKey, altKey, shiftKey, metaKey })
        },
        // The surrounding Runs dialog also binds Escape on key-up. Keep focus until it is consumed.
        onKeyUpCapture(event: { nativeEvent: Key; stopPropagation(): void }) {
            if (event.nativeEvent.key !== 'Escape') return
            event.stopPropagation()
            if (releasing.current) leave()
            releasing.current = false
        },
    } : {}
    function typed(value: string) {
        if ((ctrl || alt) && [...value].length === 1) key({ key: value })
        else text(value)
    }
    const keys = useScreenKeys({ send: key, text: typed, leave })
    const clipboard = (globalThis as { navigator?: { clipboard?: { readText?(): Promise<string> } } }).navigator?.clipboard
    async function paste() {
        report('')
        try {
            const value = await clipboard?.readText?.()
            if (!active.current) return
            if (value) text(value)
            else report('There’s no text to paste.')
        } catch {
            if (active.current) report('Couldn’t read the clipboard. Check clipboard access.')
        }
    }
    return (
        <View style={s.group}>
            <View style={[s.row, { flexWrap: 'wrap', gap: cardLayout.space }]}>
                <View {...web as React.ComponentProps<typeof View>}>
                    <TextField ref={field} accessibilityLabel={label} placeholder="Keyboard"
                        placeholderTextColor={c.sub} secureTextEntry autoCorrect={false}
                        autoComplete="off" textContentType="none" importantForAutofill="no"
                        spellCheck={false} autoCapitalize="none" submitBehavior="submit"
                        style={[s.input, { borderColor: c.edge, color: c.ink, width: editor.profile * 2 }]}
                        onBlur={() => { releasing.current = false }}
                        onSubmitEditing={() => key({ key: 'Enter' })}
                        {...keys}
                        onKeyPress={Platform.OS === 'web' || keys ? undefined : e => {
                            if (e.nativeEvent.key === 'Backspace') key({ key: 'Backspace' })
                        }}
                        onChangeText={value => {
                            field.current?.clear()
                            if (value) typed(value)
                        }} />
                </View>
                <Button title="Ctrl" active={ctrl} press={() => { control(!ctrl); field.current?.focus() }} />
                <Button title="Alt" active={alt} press={() => { alternate(!alt); field.current?.focus() }} />
                {extra.slice(0, 2).map(name => <Button key={name} title={name} label={names[name]}
                    press={() => key({ key: name })} />)}
                <Button title="More keys" expanded={more} press={() => expand(!more)} />
                {clipboard?.readText && <Button title={terminal ? 'Paste into terminal' : 'Paste into the sandbox'}
                    label="Paste" press={paste} />}
                {more && extra.slice(2).map(name => <Button key={name} title={name} label={names[name]}
                    press={() => key({ key: name })} />)}
                {more && !terminal && ['t', 'w', 'T'].map(name => <Button key={name}
                    title={'Ctrl+' + (name === 'T' ? 'Shift+' : '') + name.toUpperCase()}
                    press={() => key({ key: name, ctrlKey: true, shiftKey: name === 'T' })} />)}
            </View>
            {!!error && <T color={c.error}>{error}</T>}
        </View>
    )
}
