import React, { useEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Modal, Platform, SafeAreaView, ScrollView, StyleSheet, View } from 'react-native'
import { Pending } from './Feedback'
import type { Request } from './client'
import {
    notificationActions,
    notificationFailure,
    notificationHost,
    notificationPreference,
    type NotificationAction,
    type NotificationPreference,
} from './notificationPreference'
import type { NotificationState } from './pushHandlers'
import { useTheme } from './theme'
import { Button, Row, T, s } from './ui'

const host = notificationHost(Platform.OS, Platform.OS === 'ios' && Platform.isMacCatalyst)
const progress = {
    notifications: 'Checking notifications…',
    enableNotifications: 'Turning notifications on…',
    disableNotifications: 'Turning notifications off…',
}

export default function Notifications({ request, crew }: { request: Request; crew?: () => void }) {
    const c = useTheme()
    const [visible, show] = useState(false)
    const [result, setResult] = useState<NotificationPreference>()
    const [pending, setPending] = useState<NotificationAction>()
    const busy = useRef(false)
    const dismiss = useRef<React.ComponentRef<typeof View>>(null)

    useEffect(() => {
        if (Platform.OS === 'ios' && visible && !pending && result) {
            AccessibilityInfo.announceForAccessibility(result.title + '. ' + result.detail)
        }
    }, [visible, pending, result])

    async function run(action: NotificationAction) {
        if (busy.current) return
        busy.current = true
        // The action button leaves the tab order while the request is pending.
        if (Platform.OS === 'web') dismiss.current?.focus()
        setPending(action)
        try {
            const state = await request<NotificationState>(action)
            setResult(notificationPreference(state, action, host))
        } catch (error) {
            setResult(notificationFailure(action, error, host))
        } finally {
            setPending(undefined)
            busy.current = false
        }
    }

    function open() {
        show(true)
        void run('notifications')
    }

    const close = () => show(false)
    const action = result?.action
    const native = host !== 'web'
    const primary = action === 'enableNotifications' || (native && action === 'notifications')
    const check = !pending && result?.recheck && (
        <Button title={notificationActions.notifications} primary={native} press={() => run('notifications')} />
    )
    return (
        <>
            <Row
                title="Notifications"
                detail={native ? 'Alerts for your account on this device' : 'Your account in this browser'}
                press={open}
            />
            {visible && (
                <Modal
                    visible
                    transparent
                    accessibilityLabel="Notifications"
                    supportedOrientations={['portrait', 'landscape']}
                    onRequestClose={close}
                >
                    <View style={[StyleSheet.absoluteFill, s.muted, { backgroundColor: c.base }]} />
                    <SafeAreaView style={s.fill}>
                        <ScrollView
                            contentContainerStyle={[s.inset, { flexGrow: 1, justifyContent: 'center' }]}
                        >
                            <View
                                accessibilityViewIsModal
                                style={[
                                    s.panel,
                                    s.dialog,
                                    s.inset,
                                    { backgroundColor: c.panel, borderColor: c.line },
                                ]}
                            >
                                <View style={s.row}>
                                    <View style={s.fill}>
                                        <T kind="title">Notifications</T>
                                    </View>
                                    <Button ref={dismiss} title="Close notifications" icon="×" press={close} />
                                </View>
                                <View accessibilityLiveRegion="polite" style={s.group}>
                                    {pending ? (
                                        <Pending slow="Still waiting for a response.">{progress[pending]}</Pending>
                                    ) : result && (
                                        <>
                                            <T kind="name" color={result.error ? c.error : c.ink}>{result.title}</T>
                                            <T>{result.detail}</T>
                                            {result.note && <T kind="sub">{result.note}</T>}
                                            {result.privacy && <T kind="sub">{result.privacy}</T>}
                                        </>
                                    )}
                                </View>
                                {native && check}
                                {!pending && action && (
                                    <Button
                                        primary={primary}
                                        title={notificationActions[action]}
                                        style={!primary && { backgroundColor: c.card }}
                                        press={() => run(action)}
                                    />
                                )}
                                {!native && check}
                                {!pending && result?.crewHint && crew && (
                                    <View style={s.group}>
                                        <T kind="sub">{result.crewHint}</T>
                                        <Button title="Open Crew" mark="Crew" press={crew} />
                                    </View>
                                )}
                            </View>
                        </ScrollView>
                    </SafeAreaView>
                </Modal>
            )}
        </>
    )
}
