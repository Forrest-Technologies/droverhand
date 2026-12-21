import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, TextInput, View } from 'react-native'
import { openExternal } from './bridge'
import { call, failure } from './client'
import { checkAddress } from './checkAddress'
import { entryMarkSize, useTheme } from './theme'
import { Button, Face, Input, T, s } from './ui'

const httpsGuide = 'https://github.com/Forrest-Technologies/droverhand/blob/develop/docs/self-hosting.md#reaching-droverhand-from-other-devices'

export function Connect({ initial, connected, error, setError }: {
    initial: string
    connected: (server: string) => void
    error: string
    setError: (problem: string) => void
}) {
    const c = useTheme()
    const [address, setAddress] = useState(initial)
    const [busy, setBusy] = useState(false)
    const input = useRef<React.ComponentRef<typeof TextInput>>(null)
    const pending = useRef(false)

    // Focus only after the failed request has made the field editable again.
    useEffect(() => {
        if (busy || !error) return
        const frame = requestAnimationFrame(() => input.current?.focus())
        return () => cancelAnimationFrame(frame)
    }, [busy, error])

    async function connect() {
        if (pending.current) return
        pending.current = true
        input.current?.blur()
        setBusy(true)
        setError('')
        // Never redisplay pasted credentials or a private link after submission.
        if (/[@?#]/.test(address)) setAddress('')
        try {
            connected(await checkAddress(call, address))
        } catch (error) {
            setError(failure(error))
            setBusy(false)
            pending.current = false
        }
    }

    return (
        <ScrollView keyboardShouldPersistTaps="handled" keyboardDismissMode="interactive"
            contentContainerStyle={[s.page, { maxWidth: s.dialog.maxWidth, flexGrow: 1, justifyContent: 'center' }]}>
            <View style={[s.group, { alignItems: 'center', marginBottom: s.group.gap }]}>
                <Face full size={entryMarkSize} />
                <T kind="title" center>Connect to your server</T>
                <T kind="sub" center>DroverHand runs on a server you or someone you know hosts.</T>
            </View>
            <View style={s.group}>
                <T kind="name">Server address</T>
                <Input label="Server address" ref={input} testID="ServerAddress" placeholder=""
                    autoFocus selectTextOnFocus keyboardType="url" returnKeyType="go"
                    autoCorrect={false} autoCapitalize="none" autoComplete="off" importantForAutofill="no"
                    value={address} editable={!busy} onSubmitEditing={connect}
                    onChangeText={value => { setAddress(value); setError('') }} />
                {!error && <T kind="sub">It looks like drover.example.org</T>}
                {!!error && (
                    <View testID="ConnectProblem" accessibilityRole="alert" accessibilityLiveRegion="assertive">
                        <T color={c.error}>{error}</T>
                    </View>
                )}
                {error.includes(' did not answer over HTTPS.') && (
                    <Button title="How to serve DroverHand over HTTPS"
                        press={() => openExternal(httpsGuide).catch(() =>
                            setError('Couldn’t open the guide. Ask your server operator for the HTTPS address.'))}>
                        <T kind="name" color={c.intent} center>How to serve DroverHand over HTTPS</T>
                    </Button>
                )}
            </View>
            <View accessibilityLiveRegion="polite">
                {busy ? (
                    <View accessibilityRole="button" aria-disabled aria-busy
                        style={[s.button, { backgroundColor: c.card }]}>
                        <T kind="name" color={c.sub}>Connecting…</T>
                    </View>
                ) : <Button primary title="Connect" press={connect} />}
            </View>
        </ScrollView>
    )
}

export function ServerChoice({ server, changeServer, disabled }: {
    server: string
    changeServer?: () => void
    disabled?: boolean
}) {
    const c = useTheme()
    if (!changeServer) return <T kind="mono" one>{server}</T>
    return (
        <View>
            <T kind="mono" center select>{server}</T>
            <Button title="Use another server" press={changeServer} disabled={disabled}>
                <T kind="name" center color={c.intent}>Use another server</T>
            </Button>
        </View>
    )
}
