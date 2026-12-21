import React, { useEffect, useRef, useSyncExternalStore } from 'react'
import { View } from 'react-native'
import { browserInstall, installHelp, type BrowserPage } from './browserInstall'
import { useTheme } from './theme'
import { Button, T, s } from './ui'

const page = globalThis as unknown as BrowserPage
const app = browserInstall(page)
const help = installHelp(page)
const installation = {
    manual: help,
    available: 'Launch DroverHand in its own window.',
    asking: 'Choose whether to install in the browser prompt.',
    accepted: 'Installation requested. Check your apps for DroverHand.',
    installed: 'DroverHand is installed.',
    dismissed: 'Installation canceled. ' + help,
    failed: 'Couldn’t open the install prompt. ' + help,
}
const updates = {
    hidden: '',
    idle: '',
    checking: 'Checking for updates…',
    checked: 'No update available.',
    failed: 'Couldn’t check for updates. Check your connection and try again.',
    waiting: 'An update is ready. Applying it keeps this page open.',
    applying: 'Applying the update…',
    retry: 'Couldn’t confirm the update. Try applying it again.',
    applied: 'Update applied. Save your drafts and finish any uploads or calls before reloading to use it.',
}

export default function AppInstall() {
    const c = useTheme()
    const { install, update } = useSyncExternalStore(app.subscribe, app.snapshot)
    const status = useRef<React.ComponentRef<typeof View>>(null)
    useEffect(() => { void app.check() }, [])
    const ready = update === 'waiting' || update === 'retry'
    const check = update === 'idle' || update === 'checked' || update === 'failed'
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">On this device</T>
            <View ref={status} tabIndex={-1} accessibilityLiveRegion="polite" style={s.group}>
                <T kind="sub" color={install === 'failed' ? c.error : c.sub}>{installation[install]}</T>
                {!!updates[update] && (
                    <T color={update === 'failed' || update === 'retry' ? c.error : c.ink}>{updates[update]}</T>
                )}
            </View>
            {(install === 'available' || ready || check) && (
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    {install === 'available' && (
                        <Button
                            title="Install DroverHand"
                            primary={!ready}
                            style={ready && { backgroundColor: c.card }}
                            press={() => {
                                status.current?.focus()
                                void app.install()
                            }}
                        />
                    )}
                    {(ready || check) && (
                        <Button
                            title={ready ? 'Apply update' : 'Check for updates'}
                            primary={ready}
                            style={!ready && { backgroundColor: c.card }}
                            press={() => {
                                status.current?.focus()
                                if (ready) app.apply()
                                else void app.check(true)
                            }}
                        />
                    )}
                </View>
            )}
        </View>
    )
}
