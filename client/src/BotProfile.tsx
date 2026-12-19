import React, { useRef, useState } from 'react'
import { Keyboard, Platform, ScrollView, View, useWindowDimensions } from 'react-native'
import { Button, Icon, Input, T, s } from './ui'
import { useTheme } from './theme'
import { findSections, sections, type Section, type Summaries } from './editorSections'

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
    save,
    notice,
    locked,
    children,
}: Props) {
    const c = useTheme()
    const { fontScale } = useWindowDimensions()
    const [width, measure] = useState(0)
    const [query, search] = useState('')
    const split = width / fontScale >= 576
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
        if (Platform.OS === 'web') {
            requestAnimationFrame(() => (key ? destination.current : previous)?.focus())
        }
    }
    return (
        <View
            style={[s.fill, { width: '100%', maxWidth: 1040, alignSelf: 'center' }]}
            onLayout={({ nativeEvent }) => measure(nativeEvent.layout.width)}
        >
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button
                    title={detail ? 'Back to profile' : 'Back to crew'}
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
                                    width: Math.min(width * 0.43, 360),
                                    borderRightWidth: 1,
                                    borderColor: c.line,
                                }
                              : s.fill
                    }
                    contentContainerStyle={s.inset}
                >
                    {matches.includes('profile') && (
                        <Button
                            disabled={locked}
                            ref={selected === 'profile' ? origin : undefined}
                            title={['Edit profile', name, handle, summaries.profile.slice(0, 110)].join(
                                ', ',
                            )}
                            active={active === 'profile'}
                            style={[
                                s.row,
                                {
                                    paddingHorizontal: 8,
                                    paddingVertical: 8,
                                    backgroundColor:
                                        active === 'profile' ? c.over : (surface ?? c.panel),
                                },
                            ]}
                            press={() => go('profile')}
                        >
                            {portrait}
                            <View style={[s.fill, { gap: 4 }]}>
                                <T kind="chatName" one>
                                    {name}
                                </T>
                                <T kind="sub" one>
                                    @{handle}
                                </T>
                                <T lines={2}>{summaries.profile}</T>
                            </View>
                            <Icon name={marks.profile} color={c.sub} size={18} />
                        </Button>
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
                    <View>
                        {matches
                            .filter((key) => key !== 'profile')
                            .map((key) => (
                                <Button
                                    disabled={locked}
                                    ref={selected === key ? origin : undefined}
                                    key={key}
                                    title={sections[key][0] + ', ' + summaries[key].slice(0, 110)}
                                    active={active === key}
                                    press={() => go(key)}
                                    style={[
                                        s.item,
                                        {
                                            borderBottomWidth: active === key ? 0 : 1,
                                            borderColor: c.line,
                                            borderRadius: active === key ? s.button.borderRadius : 0,
                                        },
                                    ]}
                                >
                                    <Icon name={marks[key]} color={c.sub} size={20} />
                                    <View style={[s.fill, { gap: 4 }]}>
                                        <T kind="name">{sections[key][0]}</T>
                                        <T kind="sub" one>
                                            {summaries[key]}
                                        </T>
                                    </View>
                                    <Icon name="Next" color={c.sub} size={16} />
                                </Button>
                            ))}
                    </View>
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
                            {...(Platform.OS === 'web' ? { tabIndex: -1 as const } : {})}
                            style={s.inset}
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
