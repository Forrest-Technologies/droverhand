import React, { useMemo, useRef, useState } from 'react'
import { KeyboardAvoidingView, Platform, SafeAreaView, ScrollView, View, useWindowDimensions } from 'react-native'
import type { Bot, Request, Thread } from './client'
import { useOptions } from './EditorChoices'
import { holdFocus, speak } from './findPlatform'
import { findCommand, type FindPress } from './findShortcuts'
import { destinations, groupSize, jumpGroups, type Place } from './jumpSearch'
import { Modal } from './Modal'
import { layout, useTheme } from './theme'
import { Button, Face, Icon, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    manage: boolean
    recent: string[]
    close: () => void
    choose: (place: Place, bots: Bot[]) => void
    messages: (query: string) => void
}

type Row = {
    key: string
    heading?: string
    title: string
    detail?: string
    bot?: Bot
    press: () => void
}

export default function Jump({ request, manage, recent, close: dismiss, choose, messages }: Props) {
    const c = useTheme()
    const [restore] = useState(holdFocus)
    function close() {
        dismiss()
        requestAnimationFrame(restore)
    }
    const { width, fontScale } = useWindowDimensions()
    const wide = width / fontScale >= layout.phone
    const [query, type] = useState('')
    const [expanded, expand] = useState<string[]>([])
    const [selected, select] = useState<string>()
    const list = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const offsets = useRef(new Map<string, number>())
    const bots = useOptions<Bot[]>(request, 'bots', {})
    const chats = useOptions<Thread[]>(request, 'inbox', {})
    const places = useMemo(() => destinations(bots.data, chats.data ?? [], manage), [bots.data, chats.data, manage])
    const groups = jumpGroups(places, query, recent)
    const rows: Row[] = []
    for (const { name, items } of groups) {
        const limit = query.trim() && !expanded.includes(name) ? groupSize : items.length
        items.slice(0, limit).forEach(({ key, title, detail, place }, i) => {
            rows.push({
                key, title, detail, heading: i === 0 ? name : undefined,
                bot: place.kind === 'bot' ? place.bot : undefined,
                press: () => choose(place, bots.data ?? []),
            })
        })
        if (items.length > limit) rows.push({
            key: 'more:' + name, title: 'Show all ' + items.length + ' ' + name.toLowerCase(),
            press: () => {
                expand([...expanded, name])
                select(items[limit].key)
            },
        })
    }
    const words = query.trim()
    const count = groups.reduce((total, group) => total + group.items.length, 0)
    if (words.length >= 2) rows.push({
        key: 'messages', title: 'Search messages for “' + words + '”', press: () => messages(words),
    })
    // Typing a destination and pressing Enter must not submit the words to message search
    // while the list is still loading. The handoff needs an explicit selection.
    const index = selected ? rows.findIndex(row => row.key === selected) : count ? 0 : -1
    const current = rows[index]
    const loading = bots.loading || chats.loading
    const status = bots.loading ? 'Loading bots…' : chats.loading ? 'Loading chats…'
        : count === 0 ? 'No matching destinations.'
        : count === 1 ? '1 match' : count + ' matches'
    const announcement = [status, current?.title].filter(Boolean).join(' ')
    React.useEffect(() => { if (Platform.OS === 'ios') speak(announcement) }, [announcement])

    function move(next: number) {
        const row = rows[Math.min(Math.max(next, 0), rows.length - 1)]
        if (!row) return
        select(row.key)
        list.current?.scrollTo({ y: offsets.current.get(row.key) ?? 0, animated: false })
    }

    return (
        <Modal visible transparent={wide} accessibilityLabel="Jump" onRequestClose={close}
            supportedOrientations={['portrait', 'landscape']}>
            <SafeAreaView style={[s.fill, { backgroundColor: wide ? c.surfaces?.scrim ?? c.panel : c.base }]}>
                <KeyboardAvoidingView style={[s.fill, s.center]} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
                    <View style={{ width: '100%', height: wide ? '75%' : '100%', maxWidth: wide ? layout.inspector : undefined,
                        borderRadius: wide ? layout.sheet : 0, backgroundColor: c.base }}
                        {...(Platform.OS === 'web' ? { onKeyDown: (event: { nativeEvent: FindPress; preventDefault: () => void }) => {
                            if (findCommand(event.nativeEvent, false) === 'jump') {
                                event.preventDefault()
                                close()
                            }
                        } } : {})}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <View style={s.fill}><T kind="title">Jump</T></View>
                            <Button title="Close Jump" icon="×" press={close} />
                        </View>
                        <View style={{ padding: layout.inset, gap: layout.gap }}>
                            <Input autoFocus label="Jump to" placeholder="Bots, chats, and settings" autoCapitalize="none"
                                autoCorrect={false} returnKeyType="go" submitBehavior="submit" value={query}
                                onChangeText={value => {
                                    type(value)
                                    select(undefined)
                                    expand([])
                                    list.current?.scrollTo({ y: 0, animated: false })
                                }}
                                onSubmitEditing={() => current?.press()}
                                onKeyPress={event => {
                                    const { key, isComposing } = event.nativeEvent as FindPress
                                    if (isComposing) return
                                    if (findCommand(event.nativeEvent as FindPress, false) === 'jump') close()
                                    else if (key === 'ArrowDown') move(index + 1)
                                    else if (key === 'ArrowUp') move(index - 1)
                                    else if (key === 'Home') move(0)
                                    else if (key === 'End') move(rows.length - 1)
                                    else return
                                    event.preventDefault()
                                }} />
                            <View accessibilityLiveRegion="polite">
                                {(loading || !count) && <T kind="sub">{status}</T>}
                                <View style={{ position: 'absolute', width: layout.line, height: layout.line, overflow: 'hidden', opacity: 0 }}>
                                    <T>{loading || !count ? current?.title : announcement}</T>
                                </View>
                            </View>
                        </View>
                        <ScrollView ref={list} keyboardShouldPersistTaps="handled" contentContainerStyle={{
                            paddingHorizontal: layout.inset, paddingBottom: layout.space,
                        }}>
                            {!bots.loading && !bots.data && <Problem text="Couldn’t load bots." retry={bots.refresh} />}
                            {!chats.loading && !chats.data && <Problem text="Couldn’t load chats." retry={chats.refresh} />}
                            {rows.map(({ key, heading, title, detail, bot, press }, i) => {
                                const note = bot?.status === 'paused' ? 'Paused' : undefined
                                return (
                                    <View key={key} onLayout={e => offsets.current.set(key, e.nativeEvent.layout.y)}>
                                        {heading && <View style={{ padding: layout.gap }}><T kind="name">{heading}</T></View>}
                                        <Button title={[title, detail, note].filter(Boolean).join(', ')} press={press}
                                            active={index === i} style={[s.row, { paddingVertical: layout.gap }]}>
                                            {key === 'messages' && <Icon name="Search" color={c.sub} />}
                                            {bot && <Face bot={bot} size={layout.portrait} />}
                                            <View style={s.fill}>
                                                <T one>{title}</T>
                                                {!!detail && <T kind="sub" one>{detail}</T>}
                                            </View>
                                            {note && <T kind="sub">{note}</T>}
                                        </Button>
                                    </View>
                                )
                            })}
                        </ScrollView>
                    </View>
                </KeyboardAvoidingView>
            </SafeAreaView>
        </Modal>
    )
}
