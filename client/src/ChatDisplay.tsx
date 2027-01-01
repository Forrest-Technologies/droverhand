import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useState, useEffect } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { type Request } from './client'
import { actionName, defaults, type ChatPreferences } from './typing'
import { layout, useTheme } from './theme'
import { Button, Icon, Row, SettingSwitch, T, s } from './ui'
import { Floating } from './KnowledgePieces'
import { keyboardShortcuts, syncShortcut } from './deviceSettings'

const widths: Record<ChatPreferences['width'], string> = {
    Standard: 'Standard',
    Wide: 'Wide',
    Full: 'Full width',
}

export function useChatDisplay(request: Request) {
    const keyboard = keyboardShortcuts()
    // Do not submit plain Return before the saved choice has loaded.
    const [value, set] = useState<ChatPreferences>({ ...defaults, shortcut: 'Button', statusBar: false, contextRing: false })
    useEffect(() => {
        syncShortcut(value.shortcut)
    }, [value.shortcut])
    const [saving, settling] = useState(true),
        [error, failed] = useState(false)
    useEffect(() => {
        let active = true
        settling(true)
        request<ChatPreferences>('typing')
            .then((prefs) => {
                if (active) {
                    set(prefs)
                    failed(false)
                }
            })
            .catch(() => {
                if (active) {
                    set({ ...defaults, shortcut: 'Button' })
                    failed(true)
                }
            })
            .finally(() => {
                if (active) settling(false)
            })
        return () => {
            active = false
        }
    }, [request])
    async function select<K extends keyof ChatPreferences>(key: K, next: ChatPreferences[K], onSaved?: () => void) {
        if (saving) return
        if (key === 'moreOpen') set(current => ({ ...current, moreOpen: !!next }))
        settling(true)
        try {
            const prefs = await request<ChatPreferences>('typing', { [key]: next })
            set(prefs)
            const saved = prefs[key] === next
            failed(!saved)
            if (saved) onSaved?.()
        } catch {
            failed(true)
        } finally {
            settling(false)
        }
    }
    return { value: keyboard ? value : { ...value, shortcut: 'Modified' as const }, keyboard, saving, error, select }
}

function PreferenceError() {
    const c = useTheme()
    return (
        <View accessibilityRole="alert">
            <T kind="sub" color={c.error}>Couldn’t access chat preferences. Choose a setting to try again.</T>
        </View>
    )
}

export function ChatWidthMenu({ value, saving, error, select }: ReturnType<typeof useChatDisplay>) {
    const c = useTheme()
    return (
        <Floating title={'Chat width, ' + widths[value.width]} button={<Icon name="Width" color={c.sub} />}>
            {close => <>
                <View style={{ paddingHorizontal: layout.inset, paddingVertical: layout.gap }}>
                    <T kind="name">Chat width</T>
                </View>
                {error && <View style={{ padding: layout.inset }}><PreferenceError /></View>}
                {(Object.keys(widths) as ChatPreferences['width'][]).map(width => (
                    <Button key={width} title={widths[width]} active={value.width === width} disabled={saving}
                        style={s.row} press={() => {
                            if (width === value.width && !error) close()
                            else void select('width', width, close)
                        }}>
                        <View style={s.fill}><T>{widths[width]}</T></View>
                        {value.width === width && <T color={c.live}>✓</T>}
                    </Button>
                ))}
            </>}
        </Floating>
    )
}

export function ChatDisplay({ value, keyboard, saving, error, select, sidebar }:
    ReturnType<typeof useChatDisplay> & { sidebar?: boolean }) {
    const { panel, choose } = useSettings(),
        c = useTheme()
    function group<K extends Exclude<keyof ChatPreferences, 'statusBar' | 'contextRing' | 'moreOpen'>>(
        name: string,
        key: K,
        choices: Record<ChatPreferences[K], string>,
    ) {
        return (
            <View style={s.group}>
                <T kind="name">{name}</T>
                <View style={[s.row, { flexWrap: 'wrap', gap: s.rail.gap }]}>
                    {(Object.keys(choices) as ChatPreferences[K][]).map((item) => (
                        <Button
                            key={item}
                            title={choices[item]}
                            active={value[key] === item}
                            disabled={saving}
                            press={() => select(key, item)}
                            style={[s.row, { maxWidth: '100%' }]}
                        >
                            {value[key] === item && <T color={c.live}>✓</T>}
                            <View style={{ flexShrink: 1 }}>
                                <T color={value[key] === item ? c.live : c.ink}>{choices[item]}</T>
                            </View>
                        </Button>
                    ))}
                </View>
            </View>
        )
    }
    return (
        <>
            <Row
                title="Chat on this device"
                detail="Layout, reading and sending"
                press={() => choose('device')}
            />
            {panel === 'device' && (
                <ScreenModal
                    visible
                    accessibilityLabel="Chat on this device"
                    supportedOrientations={['portrait', 'landscape']}
                    presentationStyle="pageSheet"
                    onRequestClose={() => choose()}
                >
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button title="Close chat preferences" icon="×" press={() => choose()} />
                            <T kind="name">Chat on this device</T>
                        </View>
                        <ScrollView contentContainerStyle={[s.page, c.settings?.page]}>
                            {error && <PreferenceError />}
                            {group('Message layout', 'layout', {
                                Theme: 'Follow theme',
                                Bubbles: 'Bubbles',
                                Document: 'Document',
                            })}
                            {group('Chat width', 'width', widths)}
                            {sidebar && group('Sidebar width', 'sidebar', {
                                Narrow: 'Narrow',
                                Regular: 'Regular',
                                Roomy: 'Roomy',
                            })}
                            {group('Message timestamps', 'time', {
                                TwelveHour: '12-hour',
                                TwentyFourHour: '24-hour',
                                Relative: 'Relative',
                            })}
                            <View style={s.row}>
                                <View style={s.fill}>
                                    <T kind="name">Show conversation status bar</T>
                                    <T kind="sub">Show the model below the message field.</T>
                                </View>
                                <SettingSwitch
                                    accessibilityLabel="Show conversation status bar"
                                    value={value.statusBar}
                                    disabled={saving}
                                    onValueChange={(next) => select('statusBar', next)}
                                />
                            </View>
                            <View style={s.row}>
                                <View style={s.fill}>
                                    <T kind="name">Show how full the context is</T>
                                    <T kind="sub">Show a ring beside the model while the size of its context is known.</T>
                                </View>
                                <SettingSwitch
                                    accessibilityLabel="Show how full the context is"
                                    value={value.contextRing}
                                    disabled={saving}
                                    onValueChange={(next) => select('contextRing', next)}
                                />
                            </View>
                            <View style={s.group}>
                                {group('Chat tool call details', 'toolCalls', {
                                    Simple: 'Simple',
                                    Verbose: 'Verbose',
                                })}
                                <T kind="sub">
                                    {value.toolCalls === 'Verbose'
                                        ? 'Open a tool call to read what the bot sent and what came back.'
                                        : 'Show the name of each tool call.'}
                                </T>
                            </View>
                            {group('Long replies', 'scrolling', {
                                PauseAtStart: 'Pause at the first line',
                                FollowLatest: 'Follow the latest words',
                            })}
                            {keyboard && (
                                <View style={s.group}>
                                    {group('Send shortcut', 'shortcut', {
                                        Enter: 'Enter',
                                        Plain: 'Enter, and Ctrl or Cmd + Enter for a new line',
                                        Modified: 'Ctrl or Cmd + Enter',
                                        Button: 'Send button only',
                                    })}
                                    <T kind="sub">
                                        {value.shortcut === 'Enter'
                                            ? 'Use Shift + Enter for a new line.'
                                            : value.shortcut === 'Plain'
                                                ? 'Shift + Enter also starts a new line.'
                                                : 'Enter starts a new line.'}
                                    </T>
                                </View>
                            )}
                            {group('While the bot works', 'busy', actionName)}
                            <T kind="sub">
                                {value.busy === 'queue'
                                    ? 'Queue sends after the current reply.'
                                    : 'Steer asks the bot to change course now.'}{' '}
                                Hold the main button for the other action.
                            </T>
                        </ScrollView>
                    </SafeAreaView>
                </ScreenModal>
            )}
        </>
    )
}
