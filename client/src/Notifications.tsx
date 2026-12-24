import React, { useEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Platform, SafeAreaView, ScrollView, StyleSheet, View } from 'react-native'
import { Modal } from './Modal'
import { useSettings, useDismissal } from './ScreenNavigation'
import { androidNotificationPreference, type DeliveryPreference, type Distributor } from './androidNotificationPreference'
import { Pending, movesFocus } from './Feedback'
import type { Request } from './client'
import {
    notificationActions,
    notificationFailure,
    notificationHost,
    notificationPreference,
    type NotificationAction,
} from './notificationPreference'
import type { NotificationState } from './pushHandlers'
import { alertState, appAlerts } from './appAlerts'
import { useTheme } from './theme'
import { Button, Row, T, s } from './ui'

type Intent = NotificationAction | 'chooseDistributor' | { distributor: string }

const host = notificationHost(Platform.OS, Platform.OS === 'ios' && !!Platform.isMacCatalyst)
const progress = {
    notifications: 'Checking notifications…',
    enableNotifications: 'Turning notifications on…',
    disableNotifications: 'Turning notifications off…',
}

export default function Notifications({ request, crew }: { request: Request; crew?: () => void }) {
    const c = useTheme()
    const { panel, choose } = useSettings()
    const visible = panel === 'notifications'
    const [result, setResult] = useState<DeliveryPreference>()
    const [pending, setPending] = useState<NotificationAction>()
    const busy = useRef(false)
    const local = appAlerts()
    const dismiss = useRef<React.ComponentRef<typeof View>>(null)

    useEffect(() => {
        if (Platform.OS === 'ios' && visible && !pending && result) {
            AccessibilityInfo.announceForAccessibility(result.title + '. ' + result.detail)
        }
    }, [visible, pending, result])

    async function run(intent: Intent) {
        if (busy.current) return
        busy.current = true
        const choose = intent === 'chooseDistributor'
        const action = typeof intent === 'object' ? 'enableNotifications' : choose ? 'notifications' : intent
        // The action button leaves the tab order while the request is pending.
        if (movesFocus) dismiss.current?.focus()
        setPending(action)
        try {
            const state = typeof intent === 'object'
                ? await request<NotificationState>('enableUnifiedPush', intent)
                : local ? await alertState(local, action) : await request<NotificationState>(action)
            setResult(host === 'android'
                ? await androidNotificationPreference(request, state, action, choose)
                : notificationPreference(state, action, host))
        } catch (error) {
            setResult(notificationFailure(action, error, host))
        } finally {
            setPending(undefined)
            busy.current = false
        }
    }

    useEffect(() => {
        if (visible) void run('notifications')
    }, [visible])

    const close = () => choose()
    const action = result?.action
    const native = host !== 'web'
    const primary = !result?.openSettings && (action === 'enableNotifications' || (native && action === 'notifications'))
    const check = !pending && result?.recheck && !result.openSettings && (
        <Button title={notificationActions.notifications} primary={native} press={() => run('notifications')} />
    )
    return (
        <>
            <Row
                title="Notifications"
                detail={native ? 'Alerts for your account on this device' : 'Your account in this browser'}
                press={() => choose('notifications')}
            />
            {visible && (
                <Modal
                    visible
                    transparent
                    accessibilityLabel="Notifications"
                    supportedOrientations={['portrait', 'landscape']}
                    onRequestClose={close}
                >
                    <NotificationDismissal close={close} />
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
                                            {result.delivery && <T lines={2}>{result.delivery}</T>}
                                            <T>{result.detail}</T>
                                            {result.note && <T kind="sub">{result.note}</T>}
                                            {result.privacy && <T kind="sub">{result.privacy}</T>}
                                        </>
                                    )}
                                </View>
                                {!pending && result?.openSettings && (
                                    <Button title="Open notification settings" primary press={() => run('enableNotifications')} />
                                )}
                                {native && check}
                                {!pending && action && !(result.openSettings && action === 'notifications') && (
                                    <Button
                                        primary={primary}
                                        title={notificationActions[action]}
                                        style={!primary && { backgroundColor: c.card }}
                                        press={() => run(result.alternative === 'default' ? 'chooseDistributor' : action)}
                                    />
                                )}
                                {!pending && result?.distributors && (
                                    <DistributorChoices
                                        apps={result.distributors}
                                        enable={distributor => run({ distributor })}
                                    />
                                )}
                                {!pending && result?.alternative && (
                                    <Button
                                        title={result.alternative === 'unified'
                                            ? 'Choose a UnifiedPush app' : 'Back to notification settings'}
                                        press={() => run(result.alternative === 'unified' ? 'chooseDistributor' : 'notifications')}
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

function DistributorChoices({ apps, enable }: {
    apps: Distributor[]
    enable: (id: string) => void
}) {
    const c = useTheme()
    const [selected, select] = useState<string>()
    return (
        <>
            <View style={s.group}>
                {apps.map(({ id, name }) => (
                    <Button
                        key={id}
                        title={'Select ' + name + ' (' + id + ')'}
                        active={id === selected}
                        style={[s.item, { backgroundColor: id === selected ? c.over : c.card }]}
                        press={() => select(id)}
                    >
                        <View style={s.fill}>
                            <T kind="name" lines={2}>{name}</T>
                            <T kind="mono" color={c.sub} one>{id}</T>
                        </View>
                        {id === selected && <T kind="sub">Selected</T>}
                    </Button>
                ))}
            </View>
            <Button
                primary
                title="Turn on with UnifiedPush"
                disabled={!selected}
                press={() => selected && enable(selected)}
            />
        </>
    )
}

function NotificationDismissal({ close }: { close: () => void }) {
    useDismissal(close)
    return null
}
