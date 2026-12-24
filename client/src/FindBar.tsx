import React, { useEffect, useLayoutEffect, useRef } from 'react'
import { Platform, Text, useWindowDimensions, View } from 'react-native'
import { useBackAction } from './bridge'
import type { FindPress } from './findShortcuts'
import { focusControl } from './Feedback'
import { holdFocus, speak, tooltip } from './findPlatform'
import { layout, useTheme } from './theme'
import { Button, Icon, Input, s, T } from './ui'
import { useFindView, type FindStore } from './useConversationFind'

type Props = {
    store: FindStore
    bot: string
    /** A person asked for find, so the field takes the focus once. */
    asked: { taken: boolean }
    /** Holds whether the focus is in the bar. */
    within: React.RefObject<boolean>
    loading: boolean
    /** Set while the server holds earlier messages. */
    earlier?: () => void
    close: () => void
    /** Closes and moves to the message that holds the current match. */
    choose: () => void
}

const nextMatch = 'Next match'
const searchEarlier = 'Search earlier messages'
const closeFind = 'Close find'

export default function FindBar({ store, bot, asked, within, loading, earlier, close, choose }: Props) {
    const c = useTheme()
    const { find } = store
    const view = useFindView(store)
    const field = useRef<React.ComponentRef<typeof Input>>(null)
    const buttons = useRef(new Map<string, React.ComponentRef<typeof View>>())
    useBackAction(true, close)
    useEffect(() => () => { within.current = false }, [within])
    useLayoutEffect(() => {
        if (asked.taken) return
        asked.taken = true
        field.current?.focus()
        const text = field.current as unknown as { select?: () => void } | null
        text?.select?.()
    }, [asked])
    const words = view.spoken?.words
    useEffect(() => {
        if (words) speak(words)
    }, [view.spoken])
    function press(key: FindPress) {
        if (key.isComposing) return false
        if (key.key === 'Escape') close()
        else if (key.key !== 'Enter') return false
        else if (key.ctrlKey || key.metaKey) choose()
        else if (key.shiftKey) find.previous()
        else find.next()
        return true
    }
    const none = !view.found
    // On a phone the longer count stands beside the field, so all the buttons fit in one row.
    const { width } = useWindowDimensions()
    const beside = !!earlier && width < layout.inspector
    const reading = useRef(false)
    // The button loses the focus while it waits, and goes away with the last earlier message.
    const giveFocus = React.useEffectEvent(() => {
        if (loading || !reading.current) return
        reading.current = false
        const left = [searchEarlier, none ? closeFind : nextMatch].find(title => buttons.current.has(title))
        if (left && !holdFocus()()) focusControl(buttons.current.get(left)!)
    })
    useEffect(() => giveFocus(), [loading])
    const held = (title: string) => (node: React.ComponentRef<typeof View> | null) => {
        if (node) buttons.current.set(title, node)
        else buttons.current.delete(title)
        tooltip(node, title)
    }
    const step = (title: string, turn: string, go: () => void) => (
        <Button title={title} ref={held(title)} disabled={none} press={go} style={styles.button}>
            <View style={{ transform: [{ rotate: turn }] }}><Icon name="Next" color={none ? c.edge : c.sub} /></View>
        </Button>
    )
    const option = (title: string, name: 'matchCase' | 'wholeWord', sign: string) => (
        <Button title={title} ref={held(title)} active={view[name]} press={() => find.toggle(name)} style={styles.button}>
            <Text style={[s.name, { color: view[name] ? c.ink : c.sub },
                name === 'wholeWord' && { textDecorationLine: 'underline' }]}>{sign}</Text>
        </Button>
    )
    return (
        <View accessibilityLabel="Find" accessibilityRole="search" testID="find-bar"
            onFocus={() => { within.current = true }} onBlur={() => { within.current = false }}
            {...(Platform.OS === 'web' ? {
                onKeyDown: (event: { nativeEvent: FindPress; preventDefault: () => void }) => {
                    if (event.nativeEvent.key !== 'Escape') return
                    event.preventDefault()
                    close()
                },
            } : {})}
            style={[s.bar, styles.bar, { backgroundColor: c.panel, borderColor: c.line }]}>
            <Input ref={field} label={'Find in conversation with ' + bot} placeholder="Find in conversation"
                value={view.query} onChangeText={find.type} style={[styles.field, beside && styles.shortField]}
                autoCapitalize="none" autoCorrect={false} autoComplete="off" spellCheck={false}
                returnKeyType="next" submitBehavior="submit"
                onSubmitEditing={() => { if (Platform.OS !== 'web') find.next() }}
                {...(Platform.OS === 'windows' ? {
                    keyDownEvents: [{ code: 'Enter', shiftKey: true }, { code: 'Enter', ctrlKey: true }],
                    // Enter alone also arrives here, but it submits.
                    onKeyDown: ({ nativeEvent }: { nativeEvent: FindPress }) => {
                        if (nativeEvent.shiftKey || nativeEvent.ctrlKey) press(nativeEvent)
                    },
                } : {})}
                onKeyPress={event => {
                    if (Platform.OS === 'web' && press(event.nativeEvent as FindPress)) event.preventDefault()
                }} />
            {beside && <View style={styles.beside}><T kind="sub">{view.status}</T></View>}
            <View style={[s.row, styles.controls, beside && styles.fullRow]}>
                {!beside && <View style={styles.count}><T kind="sub">{view.status}</T></View>}
                {step('Previous match', '-90deg', find.previous)}
                {step(nextMatch, '90deg', find.next)}
                {option('Match case', 'matchCase', 'Aa')}
                {option('Whole words', 'wholeWord', 'ab')}
                {earlier && <Button title={searchEarlier} ref={held(searchEarlier)} disabled={loading}
                    press={() => {
                        reading.current = true
                        earlier()
                    }} style={beside && styles.earlier}>
                    {beside ? <T kind="sub" color={c.ink} center>{searchEarlier}</T> : undefined}
                </Button>}
                <Button title={closeFind} ref={held(closeFind)} icon="×" press={close} style={[styles.button, styles.close]} />
            </View>
            {Platform.OS === 'web' && (
                <View accessibilityLiveRegion="polite" style={styles.spoken}><T key={view.spoken?.turn}>{words}</T></View>
            )}
        </View>
    )
}

const styles = {
    bar: { flexWrap: 'wrap', minHeight: 0, rowGap: layout.small },
    field: { flexGrow: 1, flexShrink: 1, flexBasis: layout.tabletRail },
    controls: { flexGrow: 1, flexShrink: 1, maxWidth: '100%', flexWrap: 'wrap', justifyContent: 'flex-end', gap: layout.tiny },
    // A width of its own, so the buttons stay where they are while the count changes.
    count: { width: layout.target * 2, flexGrow: 1, flexShrink: 1 },
    beside: { width: layout.target * 2 + layout.space },
    shortField: { flexBasis: layout.menu },
    fullRow: { flexBasis: '100%' },
    earlier: { flexShrink: 1, flexGrow: 1, flexBasis: layout.target, paddingHorizontal: layout.small },
    button: { paddingHorizontal: layout.small },
    close: { marginLeft: 'auto' },
    // Read aloud, never seen.
    spoken: { position: 'absolute', width: layout.line, height: layout.line, overflow: 'hidden', opacity: 0 },
} as const
