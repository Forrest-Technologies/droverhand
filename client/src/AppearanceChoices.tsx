import React, { useId, useRef, useState } from 'react'
import { Platform, View, useWindowDimensions } from 'react-native'
import { Pressable } from './Pressable'
import { editor, useTheme, type Choice } from './theme'
import { themeGroups } from './appearanceSettings'
import { ThemeMiniature } from './ThemeMiniature'
import { Icon, T, s } from './ui'

type Option = { id: string; name: string; swatch?: string }
type Props<T extends Option> = {
    items: T[]
    selected?: string
    disabled: boolean
    pick: (item: T) => void
}

// One tab stop per set. Arrow keys can cross section boundaries without committing a preview.
function useOptionKeys<T extends Option>(items: T[], selected?: string) {
    const refs = useRef(new Map<string, React.ComponentRef<typeof View>>())
    const entry = items.find(t => t.id === selected) ?? items[0]
    return (item: T): Pick<React.ComponentProps<typeof Pressable>, 'ref' | 'tabIndex' | 'onKeyDown'> => ({
        ref: node => {
            if (node) refs.current.set(item.id, node)
            else refs.current.delete(item.id)
        },
        ...(Platform.OS === 'web' ? { tabIndex: entry === item ? 0 as const : -1 as const } : {}),
        onKeyDown(event) {
            const { key } = event.nativeEvent
            const index = items.indexOf(item)
            const next = key === 'Home' ? 0 : key === 'End' ? items.length - 1
                : key === 'ArrowRight' || key === 'ArrowDown' ? index + 1
                : key === 'ArrowLeft' || key === 'ArrowUp' ? index - 1 : undefined
            if (next === undefined) return
            event.preventDefault()
            refs.current.get(items[(next + items.length) % items.length].id)?.focus()
        },
    })
}

function state(selected: boolean, disabled: boolean) {
    return Platform.OS === 'web' ? { 'aria-pressed': selected } : { accessibilityState: { selected, disabled } }
}

export function Options<T extends Option>({ title, items, selected, disabled, pick }: Props<T> & { title: string }) {
    const c = useTheme()
    const keys = useOptionKeys(items, selected)
    return (
        <View style={{ gap: editor.gap }}>
            <T kind="name">{title}</T>
            <View style={[s.row, { flexWrap: 'wrap', gap: editor.small }]}>
                {items.map(item => {
                    const active = item.id === selected
                    return (
                        <Pressable key={item.id} {...keys(item)} accessibilityLabel={item.name}
                            accessibilityRole="button" {...state(active, disabled)}
                            disabled={disabled} onPress={() => pick(item)}
                            style={({ pressed }) => [s.button, s.row, {
                                paddingHorizontal: editor.gap, gap: editor.small, maxWidth: '100%',
                                backgroundColor: active || pressed ? c.over : c.panel,
                            }]}>
                            {item.swatch && <View style={{
                                backgroundColor: item.swatch, width: editor.compact, height: editor.compact,
                                borderRadius: editor.small,
                            }} />}
                            <View style={{ flexShrink: 1 }}>
                                <T color={disabled ? c.sub : c.ink}>{item.name}</T>
                            </View>
                            {active && <T color={c.intent}>✓</T>}
                        </Pressable>
                    )
                })}
            </View>
        </View>
    )
}

export function ThemeChoices({ items, selected, disabled, pick, mode, accent }: Props<Choice> & {
    mode: 'light' | 'dark' | 'black'
    accent: string
}) {
    const c = useTheme()
    const groups = themeGroups(items)
    const id = useId()
    const keys = useOptionKeys(groups.flatMap(group => group.items), selected)
    const [width, measure] = useState(0)
    const { fontScale } = useWindowDimensions()
    const wide = width / fontScale >= editor.split
    return (
        <View style={s.group} onLayout={e => measure(e.nativeEvent.layout.width)}>
            {groups.map(({ title, items }) => (
                <View key={title} style={{ gap: editor.gap }}>
                    {!!title && <T kind="name">{title}</T>}
                    <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: editor.gap }}>
                        {items.map(item => {
                            const active = item.id === selected
                            const variant = (active && item.variants.find(v => v.id === accent)) || item.variants[0]
                            const name = item.source ? item.name + ', ' + item.source : item.name
                            return (
                                <Pressable key={item.id} {...keys(item)} accessibilityLabel={name}
                                    {...(Platform.OS === 'web' && item.intent
                                        ? { 'aria-describedby': id + item.id } : { accessibilityHint: item.intent })}
                                    accessibilityRole="button"
                                    {...state(active, disabled)} disabled={disabled} onPress={() => pick(item)}
                                    style={({ pressed }) => [s.item, {
                                        width: wide ? (width - editor.gap) / 2 : '100%',
                                        backgroundColor: active || pressed ? c.over : c.panel,
                                    }]}>
                                    <ThemeMiniature colors={variant[mode]} />
                                    <View style={[s.fill, { gap: editor.small }]}>
                                        <View style={s.row}>
                                            <View style={s.fill}><T kind="name">{item.name}</T></View>
                                            {active && <T color={c.intent}>✓</T>}
                                        </View>
                                        {!!item.intent && <View nativeID={id + item.id}>
                                            <T kind="sub">{item.intent}</T>
                                        </View>}
                                        {!!item.source && (
                                            <View style={[s.row, { gap: editor.small }]}>
                                                <Icon name="Connections" size={editor.compact} color={c.sub} />
                                                <View style={s.fill}><T kind="sub">{item.source}</T></View>
                                            </View>
                                        )}
                                    </View>
                                </Pressable>
                            )
                        })}
                    </View>
                </View>
            ))}
        </View>
    )
}
