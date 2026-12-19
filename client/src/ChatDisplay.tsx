import React, { useState, useEffect } from 'react'
import { Modal, SafeAreaView, ScrollView, View } from 'react-native'
import { type Request } from './client'
import { actionName, defaults, type ChatPreferences } from './typing'
import { useTheme } from './theme'
import { Button, Row, T, s } from './ui'

export function useChatDisplay(request: Request) {
    const [value, set] = useState(defaults)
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
                    set(defaults)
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
    async function select<K extends keyof ChatPreferences>(key: K, next: ChatPreferences[K]) {
        if (saving) return
        settling(true)
        try {
            const prefs = await request<ChatPreferences>('typing', { [key]: next })
            set(prefs)
            failed(prefs[key] !== next)
        } catch {
            failed(true)
        } finally {
            settling(false)
        }
    }
    return { value, saving, error, select }
}

export function ChatDisplay({ value, saving, error, select }: ReturnType<typeof useChatDisplay>) {
    const [visible, open] = useState(false),
        c = useTheme()
    function group<K extends keyof ChatPreferences>(
        name: string,
        key: K,
        choices: Record<ChatPreferences[K], string>,
    ) {
        return (
            <View style={{ gap: 6 }}>
                <T kind="name">{name}</T>
                <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 4 }}>
                    {(Object.keys(choices) as ChatPreferences[K][]).map((item) => (
                        <Button
                            key={item}
                            title={choices[item]}
                            active={value[key] === item}
                            disabled={saving}
                            press={() => select(key, item)}
                        />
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
                press={() => open(true)}
            />
            {visible && (
                <Modal
                    visible
                    supportedOrientations={['portrait', 'landscape']}
                    presentationStyle="pageSheet"
                    onRequestClose={() => open(false)}
                >
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button title="Close chat preferences" icon="×" press={() => open(false)} />
                            <T kind="name">Chat on this device</T>
                        </View>
                        <ScrollView contentContainerStyle={s.page}>
                            {error && (
                                <T kind="sub" color={c.error}>
                                    Couldn’t keep this choice on this device.
                                </T>
                            )}
                            {group('Message layout', 'layout', {
                                Theme: 'Follow theme',
                                Bubbles: 'Bubbles',
                                Document: 'Document',
                            })}
                            {group('Chat width', 'width', {
                                Standard: 'Standard',
                                Wide: 'Wide',
                                Full: 'Full width',
                            })}
                            {group('Message timestamps', 'time', {
                                TwelveHour: '12-hour',
                                TwentyFourHour: '24-hour',
                                Relative: 'Relative',
                            })}
                            {group('Long replies', 'scrolling', {
                                PauseAtStart: 'Pause at the first line',
                                FollowLatest: 'Follow the latest words',
                            })}
                            {group('While the bot works', 'busy', actionName)}
                            <T kind="sub">
                                {value.busy === 'queue'
                                    ? 'Queue sends after the current reply.'
                                    : 'Steer asks the bot to change course now.'}{' '}
                                Hold the main button for the other action.
                            </T>
                        </ScrollView>
                    </SafeAreaView>
                </Modal>
            )}
        </>
    )
}
