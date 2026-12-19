import React, { useRef, useState } from 'react'
import { Modal, SafeAreaView, ScrollView, StyleSheet, View } from 'react-native'
import type { Request } from './client'
import {
    notificationActions,
    notificationFailure,
    notificationPreference,
    type NotificationAction,
    type NotificationPreference,
} from './notificationPreference'
import type { NotificationState } from './pushHandlers'
import { useTheme } from './theme'
import { Button, Row, T, s } from './ui'

const progress = {
    notifications: 'Checking notifications…',
    enableNotifications: 'Turning notifications on…',
    disableNotifications: 'Turning notifications off…',
}

export default function Notifications({ request }: { request: Request }) {
    const c = useTheme()
    const [visible, show] = useState(false)
    const [result, setResult] = useState<NotificationPreference>()
    const [pending, setPending] = useState<NotificationAction>()
    const busy = useRef(false)

    async function run(action: NotificationAction) {
        if (busy.current) return
        busy.current = true
        setPending(action)
        try {
            const state = await request<NotificationState>(action)
            setResult(notificationPreference(state, action))
        } catch (error) {
            setResult(notificationFailure(action, error))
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
    const enable = action === 'enableNotifications'
    return (
        <>
            <Row title="Notifications" detail="Your account on this device" press={open} />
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
                                    { backgroundColor: c.panel, borderColor: c.line },
                                ]}
                            >
                                <View style={s.row}>
                                    <View style={s.fill}>
                                        <T kind="title">Notifications</T>
                                    </View>
                                    <Button title="Close notifications" icon="×" press={close} />
                                </View>
                                <View accessibilityLiveRegion="polite" style={s.group}>
                                    <T kind="name" color={!pending && result?.error ? c.error : c.ink}>
                                        {pending ? progress[pending] : result?.title}
                                    </T>
                                    {!pending && <T>{result?.detail}</T>}
                                    {!pending && enable && (
                                        <T kind="sub">
                                            The push service receives a device identifier and an alert
                                            without message text.
                                        </T>
                                    )}
                                </View>
                                {!pending && action && (
                                    <Button
                                        primary={enable}
                                        title={notificationActions[action]}
                                        style={!enable && { backgroundColor: c.card }}
                                        press={() => run(action)}
                                    />
                                )}
                                {!pending && result?.recheck && (
                                    <Button
                                        title={notificationActions.notifications}
                                        press={() => run('notifications')}
                                    />
                                )}
                            </View>
                        </ScrollView>
                    </SafeAreaView>
                </Modal>
            )}
        </>
    )
}
