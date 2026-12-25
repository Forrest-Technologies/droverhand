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
import markSource from '../assets/mark.json'
import { officeLooks } from './character'
import CharacterArt from './CharacterArt'
import Sprite from './Sprite'
import { characterIndex, type Pose } from './poses'
import glyphs from '../assets/icons.json'
import artwork from '../assets/characters.json'
import { cardLayout, layout, useTheme } from './theme'
import type { Bot, Request } from './client'

export function BrandMark({ size = layout.mark }: { size?: number }) {
    const { light } = useTheme()
    // Inline the compact and large brandkit PNGs so every host can load them offline.
    const source = size > layout.mark ? markSource.app : light ? markSource.light : markSource.dark
    return <Image accessible={false} source={source} style={{ width: size, height: size }} />
}

/** Windows cuts a focus ring at the edge of a scrolling list, so a list that fills its panel gets room on the right. */
export const ringRoom = Platform.OS === 'windows'
    ? { list: { marginRight: -layout.small }, content: { paddingRight: layout.small } } : undefined

export const s = StyleSheet.create({
    fill: { flex: 1, minWidth: 0 },
    row: { flexDirection: 'row', alignItems: 'center', gap: layout.gap },
    group: { gap: layout.gap },
    listAction: { alignSelf: 'flex-start' },
    center: { justifyContent: 'center', alignItems: 'center' },
    workspace: { width: '100%', maxWidth: layout.workspace, alignSelf: 'center' },
    columns: { flexDirection: 'row', flexWrap: 'wrap', gap: layout.section },
    column: { flexBasis: layout.split / 2, flexGrow: 1, flexShrink: 1, minWidth: 0, gap: layout.inset },
    inset: { padding: layout.space, gap: layout.inset },
    entry: { maxWidth: layout.entry, flexGrow: 1, justifyContent: 'center' },
    page: { width: '100%', maxWidth: layout.page, alignSelf: 'center', padding: layout.space, gap: layout.inset },
    bar: {
        paddingHorizontal: layout.inset,
        paddingVertical: layout.small,
        borderBottomWidth: StyleSheet.hairlineWidth,
        minHeight: layout.header,
        flexDirection: 'row',
        alignItems: 'center',
        gap: layout.gap,
    },
    dialog: { width: '100%', maxWidth: 480, alignSelf: 'center', borderWidth: StyleSheet.hairlineWidth },
    panel: { padding: layout.space, gap: layout.gap, borderRadius: layout.card },
    button: {
        minHeight: layout.target,
        minWidth: layout.target,
        justifyContent: 'center',
        alignItems: 'center',
        paddingHorizontal: layout.inset,
        borderRadius: layout.control,
    },
    input: {
        minWidth: 0,
        minHeight: layout.target,
        fontSize: layout.chat,
        borderWidth: 1,
        paddingHorizontal: 14,
        paddingVertical: layout.gap,
        borderRadius: layout.control,
    },
    item: {
        minHeight: 60,
        padding: 10,
        gap: 12,
        borderRadius: layout.control,
        flexDirection: 'row',
        alignItems: 'center',
    },
    rail: {
        width: layout.tabletRail,
        paddingHorizontal: layout.inset,
        paddingVertical: layout.gap,
        gap: layout.small,
        borderRightWidth: StyleSheet.hairlineWidth,
    },
    title: { fontSize: layout.title, fontWeight: '600', letterSpacing: -0.4 },
    chatName: { fontSize: layout.heading, fontWeight: '600', letterSpacing: -0.4 },
    name: { fontWeight: '500', fontSize: layout.body, lineHeight: 21 },
    body: { fontSize: layout.body, lineHeight: 22 },
    sub: { fontSize: layout.caption, lineHeight: 19 },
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
    ref?: React.Ref<React.ComponentRef<typeof Text>>
}
const Disabled = React.createContext(false)
export function T({ children, kind = 'body', color, one, lines, select, center, ref }: Words) {
    const c = useTheme()
    const disabled = React.useContext(Disabled)
    return (
        <Text
            ref={ref}
            selectable={select}
            numberOfLines={one ? 1 : lines}
            accessibilityRole={kind === 'title' ? 'header' : undefined}
            style={[
                s[kind],
                kind !== 'title' && c.desktop?.text[kind],
                c.settings?.text[kind],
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
    size ??= c.settings?.icon ?? c.desktop?.icon ?? layout.icon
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
/** Left alone, the list around a row on Windows scrolls with these keys. */
export const listKeys = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].map(code => ({ code }))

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
    monochrome,
    destructive,
    mark,
    label,
    tabIndex,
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
    monochrome?: boolean
    destructive?: boolean
    mark?: keyof typeof glyphs
    label?: string
    /** Out of the browser's Tab order. Only for an action that has a key of its own. */
    tabIndex?: -1
    style?: StyleProp<ViewStyle>
    children?: React.ReactNode
}) {
    const c = useTheme()
    const target = c.settings?.target ?? c.desktop?.target
    const ink = disabled ? c.sub : destructive ? (primary ? c.base : c.error)
        : primary ? monochrome ? c.base : c.on : active ? c.ink : icon ? c.sub : c.ink
    return (
        <Pressable
            ref={ref}
            accessibilityLabel={title}
            accessibilityRole="button"
            disabled={disabled}
            {...(Platform.OS === 'web'
                ? { 'aria-pressed': active, 'aria-expanded': expanded, tabIndex }
                : { accessibilityState: { disabled, selected: active, expanded } })}
            onLongPress={hold}
            onPress={press}
            style={({ pressed, hovered }: { pressed: boolean; hovered?: boolean }) => [
                s.button,
                target !== undefined && { minHeight: target, minWidth: target },
                {
                    backgroundColor: primary && !disabled ? (destructive ? c.error : monochrome ? c.ink : c.intent)
                        : pressed || active || primary ? c.over : hovered && !disabled ? c.card : 'transparent',
                    maxWidth: '100%',
                    outlineColor: c.sub,
                },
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
                                fontSize: icon ? c.settings?.icon ?? c.desktop?.icon ?? layout.icon
                                    : c.settings?.button ?? c.desktop?.text.body.fontSize ?? layout.label,
                                fontWeight: '500',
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
    const [focused, focus] = React.useState(false)
    // Catalyst can scroll a prefilled text view to the last paragraph as it
    // lays out. Start at the top once, before a person places the caret.
    const opening = useRef<React.ComponentRef<typeof TextInput>>(null)
    const startAtTop = c.settings && Platform.OS === 'ios' && Platform.isMacCatalyst &&
        props.multiline && props.value && !props.autoFocus && !props.selection
    useEffect(() => {
        const input = opening.current
        if (input && !input.isFocused()) input.setSelection(0, 0)
    }, [])
    return (
        <TextField
            accessibilityLabel={label}
            placeholder={label}
            placeholderTextColor={c.sub}
            keyboardAppearance={c.light ? 'light' : 'dark'}
            {...props}
            ref={props.ref ?? (startAtTop ? opening : undefined)}
            onFocus={event => { focus(true); props.onFocus?.(event) }}
            onBlur={event => { focus(false); props.onBlur?.(event) }}
            style={[
                s.input,
                c.settings?.input,
                props.multiline && c.settings?.writing,
                { backgroundColor: c.card, borderColor: focused ? c.sub : c.edge, color: c.ink, outlineColor: c.sub },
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
    const automatic = officeLooks[key] ?? officeLooks[0]
    const fallback =
        photo && photo.id === bot?.fileId ? (
            <Image
                // Windows keeps the size of the first picture, so another photo needs a new view.
                key={Platform.OS === 'windows' ? photo.id : undefined}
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
        ) : c.quiet ? (
            <CharacterArt decorative look={automatic} size={size} full={full} pose={state} />
        ) : (
            <Image
                accessible={false}
                source={{ uri: artwork[key % artwork.length][full ? 'Full' : state] }}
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
                    <Icon name={symbols[icon]} color={c.sub} />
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
            {press && !tag && !active && <Icon name="Next" color={c.sub} size={layout.smallIcon} />}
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
            style={[s.item, c.settings && { padding: layout.inset }, { justifyContent: 'flex-start' }]}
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

/** A labelled switch on its own row. */
export function Toggle({
    label,
    value,
    change,
    identifier,
    disabled,
}: {
    label: string
    value: boolean
    change: (next: boolean) => void
    identifier?: string
    disabled?: boolean
}) {
    return (
        <View style={s.row}>
            <View style={s.fill}>
                <T>{label}</T>
                {!!identifier && (
                    <T one kind="mono">
                        {identifier}
                    </T>
                )}
            </View>
            <SettingSwitch
                accessibilityLabel={identifier ? label + ', ' + identifier : label}
                value={value}
                disabled={disabled}
                onValueChange={change}
            />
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
        <View style={{ minWidth: layout.target, minHeight: layout.target, alignItems: 'center', justifyContent: 'center' }}>
            <Switch
                {...props}
                hitSlop={{ top: 9, bottom: 9, left: 0, right: 0 }}
                trackColor={{ true: c.intent, false: c.edge }}
            />
        </View>
    )
}
