import React, { useLayoutEffect, useRef, useState } from 'react'
import { Image, Platform, Pressable, StyleSheet, View, type TextInput } from 'react-native'
import { screenHeight, screenPoint, screenWidth, type ScreenPoint } from './screenAccess'
import { useTheme } from './theme'
import { Button, Input, s, T } from './ui'

type Picture = { screenshot: string; width: number; height: number }

export function ScreenTarget({
    picture,
    initial,
    failed,
    children,
    interactive = true,
}: {
    picture: Picture
    initial?: ScreenPoint
    failed: () => void
    children: (point?: ScreenPoint) => React.ReactNode
    interactive?: boolean
}) {
    const c = useTheme()
    const first = useRef<React.ComponentRef<typeof TextInput>>(null)
    const [size, measure] = useState({ width: 0, height: 0 })
    const [ready, loaded] = useState(false)
    const [x, setX] = useState(initial?.x.toString() ?? '')
    const [y, setY] = useState(initial?.y.toString() ?? '')
    const point = coordinates(x, y)
    function change(left: string, top: string) {
        setX(left)
        setY(top)
    }
    const diameter = s.body.lineHeight
    return (
        <View style={s.group}>
            <Pressable
                accessibilityRole={interactive ? 'button' : 'image'}
                accessibilityLabel={
                    interactive ? 'Choose a point on the sandbox screen' : 'Sandbox screen picture'
                }
                disabled={!ready || !interactive}
                style={{
                    width: '100%',
                    aspectRatio: picture.width / picture.height,
                    overflow: 'hidden',
                }}
                onLayout={({ nativeEvent }) => measure(nativeEvent.layout)}
                onKeyDown={(event) => {
                    if (event.nativeEvent.key === 'Enter' || event.nativeEvent.key === ' ') {
                        event.preventDefault()
                        first.current?.focus()
                    }
                }}
                onPress={({ nativeEvent }) => {
                    // Browser clicks supply offsets. A keyboard activation goes to the coordinate fields.
                    const event = nativeEvent as typeof nativeEvent & {
                        offsetX?: number
                        offsetY?: number
                        detail?: number
                    }
                    if (!interactive) return
                    if (Platform.OS === 'web' && !event.detail) return first.current?.focus()
                    const next = screenPoint(
                        event.offsetX ?? event.locationX,
                        event.offsetY ?? event.locationY,
                        size.width,
                        size.height,
                    )
                    if (!next) first.current?.focus()
                    else change(String(next.x), String(next.y))
                }}
            >
                <View pointerEvents="none" style={StyleSheet.absoluteFill}>
                    <Image
                        accessible={false}
                        source={{ uri: picture.screenshot }}
                        style={s.fill}
                        resizeMode="stretch"
                        onLoad={() => loaded(true)}
                        onError={failed}
                    />
                    {ready && point && (
                        <View
                            style={{
                                position: 'absolute',
                                width: diameter,
                                height: diameter,
                                borderRadius: diameter,
                                borderColor: c.intent,
                                borderWidth: StyleSheet.hairlineWidth * 3,
                                left: (size.width * point.x) / screenWidth - diameter / 2,
                                top: (size.height * point.y) / screenHeight - diameter / 2,
                            }}
                        />
                    )}
                </View>
            </Pressable>
            {ready && interactive ? (
                <View style={s.row}>
                    <T kind="sub">X</T>
                    <Input
                        label="Target X"
                        keyboardType="number-pad"
                        style={s.fill}
                        value={x}
                        ref={first}
                        onChangeText={(v) => change(v, y)}
                    />
                    <T kind="sub">Y</T>
                    <Input
                        label="Target Y"
                        keyboardType="number-pad"
                        style={s.fill}
                        value={y}
                        onChangeText={(v) => change(x, v)}
                    />
                </View>
            ) : !ready ? (
                <T>Loading picture…</T>
            ) : null}
            {ready && interactive && !point && (
                <T kind="sub">Choose a point or enter X (0–1023) and Y (0–767).</T>
            )}
            {ready && interactive && children(point)}
        </View>
    )
}

function coordinates(x: string, y: string): ScreenPoint | undefined {
    if (/^\d+$/.test(x) && /^\d+$/.test(y) && Number(x) < screenWidth && Number(y) < screenHeight) {
        return { x: Number(x), y: Number(y) }
    }
}

// Keep typed text out of render state and clear the native field before dispatch.
export function MaskedEntry({
    label,
    title,
    send,
    primary,
}: {
    label: string
    title: string
    send: (text: string) => void
    primary?: boolean
}) {
    const value = useRef('')
    const field = useRef<React.ComponentRef<typeof TextInput>>(null)
    const [filled, enable] = useState(false)
    useLayoutEffect(
        () => () => {
            value.current = ''
        },
        [],
    )
    function submit() {
        const text = value.current
        value.current = ''
        field.current?.clear()
        enable(false)
        if (text) send(text)
    }
    return (
        <View style={s.group}>
            <Input
                ref={field}
                label={label}
                secureTextEntry
                autoComplete="off"
                textContentType="none"
                importantForAutofill="no"
                autoCorrect={false}
                autoCapitalize="none"
                spellCheck={false}
                onChangeText={(text) => {
                    value.current = text
                    enable(!!text)
                }}
            />
            <Button title={title} primary={primary} disabled={!filled} press={submit} />
        </View>
    )
}
