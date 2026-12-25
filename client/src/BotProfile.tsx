import React, { useRef, useState } from 'react'
import { Keyboard, ScrollView, View, useWindowDimensions } from 'react-native'
import { movesFocus } from './Feedback'
import { Button, Icon, Input, T, s } from './ui'
import { editor as e, useTheme } from './theme'
import { findSections, groups, sections, type Section, type Summaries } from './editorSections'

const marks = {
    profile: 'Pencil',
    instructions: 'File',
    look: 'Personal',
    voice: 'Chats',
    avatar: 'Expand',
    model: 'Connections',
    fallbacks: 'Refresh',
    limits: 'Controls',
    behavior: 'Reply',
    compaction: 'Chats',
    runs: 'Controls',
    approvals: 'Settings',
    tools: 'Projects',
    skills: 'File',
    rules: 'File',
    routines: 'Refresh',
    sandbox: 'Controls',
    team: 'Crew',
} as const

type Props = {
    surface?: string
    portrait: React.ReactNode
    name: string
    handle: string
    summaries: Summaries
    hasDefinition: boolean
    selected?: Section
    select: (section?: Section) => void
    back: () => void
    backButton: React.RefObject<React.ComponentRef<typeof View> | null>
    backTitle: string
    save: React.ReactNode
    notice: React.ReactNode
    locked: boolean
    children: (section: Section) => React.ReactNode
}

export default function BotProfile({
    surface,
    portrait,
    name,
    handle,
    summaries,
    hasDefinition,
    selected,
    select,
    back,
    backButton,
    backTitle,
    save,
    notice,
    locked,
    children,
}: Props) {
    const c = useTheme()
    const { fontScale } = useWindowDimensions()
    const [width, measure] = useState(0)
    const [query, search] = useState('')
    const rail = c.settings ?? e
    const split = c.settings ? width >= c.settings.split : width / fontScale >= e.split
    const active = selected ?? (split ? 'instructions' : undefined)
    const detail = !split && !!selected
    const matches = findSections(query, summaries).filter(
        (key) => hasDefinition || (!['rules', 'routines', 'sandbox', 'runs', 'compaction', 'fallbacks'].includes(key)),
    )
    const destination = useRef<React.ComponentRef<typeof View>>(null)
    const origin = useRef<React.ComponentRef<typeof View>>(null)
    function go(key?: Section) {
        Keyboard.dismiss()
        const previous = origin.current
        select(key)
        if (movesFocus) {
            requestAnimationFrame(() => (key ? destination.current : previous)?.focus())
        }
    }
    return (
        <View
            style={[s.fill, { width: '100%', maxWidth: c.settings?.workspace ?? e.maxWidth, alignSelf: 'center' }]}
            onLayout={({ nativeEvent }) => measure(nativeEvent.layout.width)}
        >
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button
                    ref={backButton}
                    title={detail ? 'Back to profile' : backTitle}
                    icon="‹"
                    disabled={locked}
                    press={detail ? () => go() : back}
                />
                <View style={s.fill}>
                    <T kind="chatName" one>
                        {detail ? sections[selected][0] : 'Edit bot'}
                    </T>
                    {detail && (
                        <T kind="sub" one>
                            {name}
                        </T>
                    )}
                </View>
                {save}
            </View>
            {notice}
            <View style={[s.fill, { flexDirection: 'row' }]}>
                <ScrollView
                    keyboardShouldPersistTaps="handled"
                    style={
                        detail
                            ? { display: 'none' }
                            : split
                              ? {
                                    flexGrow: 0,
                                    flexShrink: 0,
                                    width: Math.min(width * rail.railRatio, rail.navigation),
                                    backgroundColor: c.panel,
                                    borderRightWidth: e.hairline,
                                    borderColor: c.line,
                                }
                              : s.fill
                    }
                    contentContainerStyle={[s.inset, c.settings && { gap: c.settings.inset.gap }]}
                >
                    {(matches.includes('profile') || matches.includes('look')) && (
                        <View style={[s.row, { alignItems: 'stretch' }]}>
                            {matches.includes('look') && (
                                <Button
                                    ref={selected === 'look' ? origin : undefined}
                                    disabled={locked}
                                    title={'Look, ' + summaries.look}
                                    active={active === 'look'}
                                    style={{
                                        flex: matches.includes('profile') ? undefined : 1,
                                        padding: e.gap,
                                        backgroundColor: active === 'look' ? c.over : surface ?? c.panel,
                                    }}
                                    press={() => go('look')}
                                >
                                    {portrait}
                                    <T kind="sub" color={c.intent}>Look</T>
                                </Button>
                            )}
                            {matches.includes('profile') && (
                                <Button
                                    disabled={locked}
                                    ref={selected === 'profile' ? origin : undefined}
                                    title={['Edit profile', name, handle, summaries.profile.slice(0, 110)].join(', ')}
                                    active={active === 'profile'}
                                    style={[s.row, s.fill, { padding: e.gap }]}
                                    press={() => go('profile')}
                                >
                                    <View style={[s.fill, { gap: e.small }]}>
                                        <T kind="chatName" lines={c.settings ? 2 : 1}>{name}</T>
                                        <T kind="sub" one>@{handle}</T>
                                        <T lines={2}>{summaries.profile}</T>
                                    </View>
                                    <Icon name={marks.profile} color={c.sub} size={e.compact} />
                                </Button>
                            )}
                        </View>
                    )}
                    <Input
                        label="Find a setting"
                        editable={!locked}
                        value={query}
                        onChangeText={search}
                        autoCorrect={false}
                        autoCapitalize="none"
                        returnKeyType="search"
                        onSubmitEditing={() => {
                            if (matches.length === 1) go(matches[0])
                        }}
                    />
                    {!matches.length && (
                        <View style={s.group}>
                            <T>No matching settings.</T>
                            <Button title="Clear search" press={() => search('')} />
                        </View>
                    )}
                    {groups.map(([title, keys]) => {
                        const visible = keys.filter(key => matches.includes(key))
                        if (!visible.length) return null
                        return (
                            <View key={title} style={{ gap: e.small }}>
                                {!query.trim() && <T kind="sub">{title}</T>}
                                {visible.map(key => (
                                    <Button
                                        disabled={locked}
                                        ref={selected === key ? origin : undefined}
                                        key={key}
                                        title={sections[key][0] + ', ' + summaries[key].slice(0, 110)}
                                        active={active === key}
                                        press={() => go(key)}
                                        style={[s.item, { padding: c.settings ? e.inset : e.gap }]}
                                    >
                                        <Icon name={marks[key]} color={active === key ? c.intent : c.sub} size={e.icon} />
                                        <View style={s.fill}>
                                            <T kind="name">{sections[key][0]}</T>
                                            <T kind="sub" one>{summaries[key]}</T>
                                        </View>
                                        {!split && <Icon name="Next" color={c.sub} size={e.compact} />}
                                    </Button>
                                ))}
                            </View>
                        )
                    })}
                </ScrollView>
                {active && (
                    <ScrollView
                        key={active}
                        style={s.fill}
                        keyboardShouldPersistTaps="handled"
                        automaticallyAdjustKeyboardInsets
                        keyboardDismissMode="interactive"
                    >
                        <View
                            ref={destination}
                            accessibilityLabel={sections[active][0]}
                            onFocusCapture={() => {
                                if (!selected) select(active)
                            }}
                            {...(movesFocus ? { tabIndex: -1 as const } : {})}
                            style={[s.inset, c.settings?.inset]}
                        >
                            {split && <T kind="title">{sections[active][0]}</T>}
                            {children(active)}
                        </View>
                    </ScrollView>
                )}
            </View>
        </View>
    )
}
