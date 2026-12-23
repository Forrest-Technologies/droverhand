import React, { useEffect, useRef } from 'react'
import {
    Platform,
    Switch,
    Animated,
    Image,
    StyleSheet,
    Text,
    type TextInput,
    View,
    type TextInputProps,
    type ViewStyle,
    type StyleProp,
} from 'react-native'
import { Pressable } from './Pressable'
import { TextField } from './TextField'
import CharacterArt from './CharacterArt'
import Sprite from './Sprite'
import { characterIndex, type Pose } from './poses'
import glyphs from '../assets/icons.json'
import artwork from '../assets/characters.json'
import { cardLayout, useTheme } from './theme'
import type { Bot, Request } from './client'

export const s = StyleSheet.create({
    fill: { flex: 1 },
    row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
    group: { gap: 10 },
    center: { justifyContent: 'center', alignItems: 'center' },
    inset: { padding: 18, gap: 14 },
    page: { width: '100%', maxWidth: 790, alignSelf: 'center', padding: 18, gap: 14 },
    bar: {
        paddingHorizontal: 12,
        paddingVertical: 8,
        borderBottomWidth: StyleSheet.hairlineWidth,
        minHeight: 62,
        flexDirection: 'row',
        alignItems: 'center',
        gap: 8,
    },
    dialog: { width: '100%', maxWidth: 480, alignSelf: 'center', borderWidth: StyleSheet.hairlineWidth },
    panel: { padding: 16, gap: 8, borderRadius: 18 },
    button: {
        minHeight: 48,
        minWidth: 48,
        justifyContent: 'center',
        alignItems: 'center',
        paddingHorizontal: 12,
        borderRadius: 14,
    },
    input: {
        minWidth: 0,
        minHeight: 49,
        fontSize: 17,
        borderWidth: 1,
        paddingHorizontal: 14,
        paddingVertical: 11,
        borderRadius: 14,
    },
    item: {
        minHeight: 60,
        padding: 10,
        gap: 12,
        borderRadius: 14,
        flexDirection: 'row',
        alignItems: 'center',
    },
    rail: {
        width: 282,
        paddingHorizontal: 12,
        paddingVertical: 10,
        gap: 6,
        borderRightWidth: StyleSheet.hairlineWidth,
    },
    title: { fontSize: 26, fontWeight: '700', letterSpacing: -0.6 },
    chatName: { fontSize: 19, fontWeight: '700', letterSpacing: -0.4 },
    name: { fontWeight: '600', fontSize: 17 },
    body: { fontSize: 16, lineHeight: 23 },
    sub: { fontSize: 14, lineHeight: 20 },
    mono: { fontFamily: Platform.select({ ios: 'Menlo', windows: 'Consolas', default: 'monospace' }), fontSize: 14, lineHeight: 20 },
    muted: { opacity: 0.54 },
})
type Words = {
    children: React.ReactNode
    kind?: 'title' | 'chatName' | 'name' | 'body' | 'sub' | 'mono'
    color?: string
    one?: boolean
    lines?: number
    select?: boolean
    center?: boolean
}
const Disabled = React.createContext(false)
export function T({ children, kind = 'body', color, one, lines, select, center }: Words) {
    const c = useTheme()
    const disabled = React.useContext(Disabled)
    return (
        <Text
            selectable={select}
            numberOfLines={one ? 1 : lines}
            accessibilityRole={kind === 'title' ? 'header' : undefined}
            style={[
                s[kind],
                kind !== 'title' && c.desktop?.text[kind],
                {
                    color: disabled ? c.sub : color ?? (kind === 'sub' ? c.sub : c.ink),
                    textAlign: center ? 'center' : 'left',
                },
            ]}
        >
            {children}
        </Text>
    )
}
const symbols: Record<string, keyof typeof glyphs> = {
    '›': 'Next',
    '↻': 'Refresh',
    '‹': 'Back',
    '☰': 'Menu',
    '↑': 'Send',
    '×': 'Close',
    '+': 'Plus',
    '…': 'More',
    '▱': 'Projects',
    '⌁': 'Connections',
    '♧': 'Crew',
}
export function Icon({
    name,
    color,
    size,
}: {
    name: keyof typeof glyphs
    color: string
    size?: number
}) {
    const disabled = React.useContext(Disabled)
    const c = useTheme()
    size ??= c.desktop?.icon ?? 23
    const tint = disabled ? c.sub : color
    return (
        <Image
            // Windows never redraws an image whose tint changes, so a new tint is a new image.
            key={Platform.OS === 'windows' ? tint : undefined}
            accessible={false}
            source={{ uri: glyphs[name] }}
            style={{ width: size, height: size, tintColor: tint }}
        />
    )
}
export function Button({
    ref,
    title,
    icon,
    press,
    hold,
    active,
    expanded,
    disabled,
    primary,
    destructive,
    mark,
    label,
    style,
    children,
}: {
    title: string
    ref?: React.Ref<React.ComponentRef<typeof View>>
    icon?: string
    press: () => void
    hold?: () => void
    active?: boolean
    expanded?: boolean
    disabled?: boolean
    primary?: boolean
    destructive?: boolean
    mark?: keyof typeof glyphs
    label?: string
    style?: StyleProp<ViewStyle>
    children?: React.ReactNode
}) {
    const c = useTheme()
    const ink = disabled ? c.sub : destructive ? (primary ? c.base : c.error)
        : primary ? c.on : active ? c.live : c.ink
    return (
        <Pressable
            ref={ref}
            accessibilityLabel={title}
            accessibilityRole="button"
            disabled={disabled}
            {...(Platform.OS === 'web'
                ? { 'aria-pressed': active, 'aria-expanded': expanded }
                : { accessibilityState: { disabled, selected: active, expanded } })}
            onLongPress={hold}
            onPress={press}
            style={({ pressed }) => [
                s.button,
                c.desktop && { minHeight: c.desktop.target, minWidth: c.desktop.target },
                { backgroundColor: primary && !disabled ? (destructive ? c.error : c.intent) : pressed || active || primary ? c.over : 'transparent' },
                style,
                pressed && { transform: [{ scale: cardLayout.pressedScale }] },
            ]}
        >
            {children != null ? <Disabled.Provider value={!!disabled}>{children}</Disabled.Provider> :
                (icon && symbols[icon] ? (
                    <Icon name={symbols[icon]} color={ink} />
                ) : (
                    <View style={[s.row, { maxWidth: '100%' }]}>
                        {mark && <Icon name={mark} size={cardLayout.mark} color={ink} />}
                        <Text
                            style={{
                                flexShrink: 1,
                                textAlign: 'center',
                                color: ink,
                                fontSize: icon ? c.desktop?.icon ?? 23 : c.desktop?.text.body.fontSize ?? 16,
                                fontWeight: '600',
                            }}
                        >
                            {icon ?? label ?? title}
                        </Text>
                    </View>
                ))}
        </Pressable>
    )
}
export function Input({
    label,
    ...props
}: TextInputProps & { label: string; ref?: React.Ref<React.ComponentRef<typeof TextInput>> }) {
    const c = useTheme()
    return (
        <TextField
            accessibilityLabel={label}
            placeholder={label}
            placeholderTextColor={c.sub}
            keyboardAppearance={c.light ? 'light' : 'dark'}
            {...props}
            style={[
                s.input,
                { backgroundColor: c.card, borderColor: c.edge, color: c.ink },
                props.style,
            ]}
        />
    )
}
export const Characters = React.createContext<ReadonlyMap<string, number>>(new Map())
export const Pictures = React.createContext<((file: string) => Promise<string | null>) | undefined>(
    undefined,
)
export function Face({
    bot,
    size = 40,
    full = false,
    working = false,
    index,
    pose,
}: {
    pose?: Pose
    bot?: Bot
    size?: number
    full?: boolean
    working?: boolean
    index?: number
}) {
    const c = useTheme()
    const load = React.useContext(Pictures)
    const [photo, setPhoto] = React.useState<{ id: string; uri: string }>()
    useEffect(() => {
        let active = true
        const id = bot?.fileId
        if (id && load)
            load(id)
                .then((uri) => {
                    if (active && uri) setPhoto({ id, uri })
                })
                .catch(() => {})
        return () => {
            active = false
        }
    }, [load, bot?.fileId])
    const [sprite, setSprite] = React.useState<{ id: string; uri: string }>()
    useEffect(() => {
        let active = true
        const id = bot?.sheetFileId
        if (id && load && bot?.sheet)
            load(id)
                .then((uri) => {
                    if (active && uri) setSprite({ id, uri })
                })
                .catch(() => {})
        return () => {
            active = false
        }
    }, [load, bot?.sheetFileId, bot?.sheet])
    const state = pose ?? (working ? 'Thinking' : 'Rest')
    const useSheet = !!bot?.sheet && !!sprite && sprite.id === bot?.sheetFileId
    const shift = useRef(new Animated.Value(0)).current
    const cycle = state === 'Tool' ? c.motion?.travel : c.motion?.breath
    const fade = c.motion?.live === 'fade' ? c.motion.base : 0
    useEffect(() => {
        if (!working || useSheet || !cycle) return
        const step = (toValue: number) =>
            Animated.timing(shift, { toValue, duration: fade || cycle / 2, useNativeDriver: true })
        if (fade) shift.setValue(-3)
        const animation = fade ? step(0) : Animated.loop(Animated.sequence([step(-3), step(0)]))
        animation.start()
        return () => {
            animation.stop()
            shift.setValue(0)
        }
    }, [working, shift, useSheet, cycle, fade])
    const choices = React.useContext(Characters)
    const key = index ?? choices.get(bot?.id ?? '') ?? characterIndex(bot?.id)
    const fallback =
        photo && photo.id === bot?.fileId ? (
            <Image
                accessible={false}
                source={{ uri: photo.uri }}
                style={{ width: size, height: size, borderRadius: size * 0.48 }}
            />
        ) : bot?.emoji ? (
            <Text
                adjustsFontSizeToFit
                numberOfLines={1}
                style={{
                    maxWidth: size,
                    color: c.ink,
                    fontSize: /^[a-z0-9]+$/i.test(bot.emoji)
                        ? size / Math.max(1.35, bot.emoji.length * 0.8)
                        : size * 0.74,
                }}
            >
                {bot.emoji}
            </Text>
        ) : bot?.character ? (
            <CharacterArt look={bot.character} size={size} full={full} pose={state} />
        ) : (
            <Image
                accessible={false}
                source={{ uri: artwork[key][full ? 'Full' : state] }}
                style={{ width: size, height: full ? size * 1.22 : size * 0.84 }}
                resizeMode="contain"
            />
        )
    return (
        <Animated.View
            accessible={false}
            style={[
                s.center,
                {
                    width: size,
                    height: full ? size * 1.22 : size,
                    opacity: fade ? shift.interpolate({ inputRange: [-3, 0], outputRange: [s.muted.opacity, 1] }) : 1,
                    transform: fade ? undefined : [
                        { translateY: shift },
                        {
                            rotate: shift.interpolate({
                                inputRange: [-3, 0],
                                outputRange: [key === 1 ? '5deg' : '-4deg', '0deg'],
                            }),
                        },
                    ],
                },
            ]}
        >
            {useSheet ? (
                <Sprite
                    sheet={bot!.sheet!}
                    pose={state}
                    uri={sprite!.uri}
                    size={size}
                    fallback={fallback}
                />
            ) : (
                fallback
            )}
        </Animated.View>
    )
}
export function Row({
    ref,
    disabled,
    wrap,
    title,
    detail,
    icon,
    face,
    active,
    press,
    tag,
}: {
    ref?: React.Ref<React.ComponentRef<typeof View>>
    disabled?: boolean
    wrap?: boolean
    title: string
    detail?: string
    icon?: string
    face?: React.ReactNode
    active?: boolean
    press?: () => void
    tag?: string
}) {
    const c = useTheme()
    const body = (
        <>
            {face}
            {icon &&
                (symbols[icon] ? (
                    <Icon name={symbols[icon]} color={c.live} />
                ) : (
                    <Text style={{ width: 28, textAlign: 'center', color: c.live, fontSize: 22 }}>
                        {icon}
                    </Text>
                ))}
            <View style={s.fill}>
                <T kind="name" one={!wrap}>
                    {title}
                </T>
                {!!detail && (
                    <T kind="sub" one>
                        {detail}
                    </T>
                )}
            </View>
            {tag && (
                <T kind="sub" color={c.live}>
                    {tag}
                </T>
            )}
        </>
    )
    return press ? (
        <Button
            title={title}
            ref={ref}
            disabled={disabled}
            active={active}
            style={[s.item, { justifyContent: 'flex-start' }]}
            press={press}
        >
            {body}
        </Button>
    ) : (
        <View style={s.item}>{body}</View>
    )
}
export function Problem({ text, retry }: { text: string; retry?: () => void }) {
    const c = useTheme()
    return (
        <View accessibilityRole="alert" style={[s.panel, { backgroundColor: c.panel }]}>
            <T color={c.error}>{text}</T>
            {retry && <Button press={retry} title="Try again" />}
        </View>
    )
}

export function SettingSwitch(props: React.ComponentProps<typeof Switch>) {
    const c = useTheme()
    // The web Switch limits its input to the height of the thumb, even with hitSlop.
    // The Windows Switch loses its track while disabled.
    if (Platform.OS === 'web' || Platform.OS === 'windows') {
        return (
            <Pressable
                // On the web, Pressable handles Enter, but only binds Space for the button role.
                onKeyDown={Platform.OS === 'web' ? (event) => {
                    if (event.nativeEvent.key !== ' ' || props.disabled) return
                    event.preventDefault()
                    if (!event.nativeEvent.repeat) props.onValueChange?.(!props.value)
                } : undefined}
                accessibilityRole="switch"
                accessibilityLabel={props.accessibilityLabel}
                aria-checked={!!props.value}
                accessibilityState={{ checked: !!props.value, disabled: !!props.disabled }}
                disabled={props.disabled}
                onPress={() => props.onValueChange?.(!props.value)}
                style={[s.center, { width: 48, height: 48 }]}
            >
                <View
                    style={{
                        width: 44,
                        padding: 3,
                        borderRadius: 12,
                        alignItems: props.value ? 'flex-end' : 'flex-start',
                        backgroundColor: props.value ? c.intent : c.edge,
                    }}
                >
                    <View
                        style={{
                            width: 18,
                            height: 18,
                            borderRadius: 9,
                            backgroundColor: props.value ? c.on : c.base,
                        }}
                    />
                </View>
            </Pressable>
        )
    }
    return (
        <View style={{ minWidth: 48, minHeight: 48, alignItems: 'center', justifyContent: 'center' }}>
            <Switch
                {...props}
                hitSlop={{ top: 9, bottom: 9, left: 0, right: 0 }}
                trackColor={{ true: c.intent, false: c.edge }}
            />
        </View>
    )
}
