import { Inspector } from './ScreenNavigation'
import React, { useState } from 'react'
import { ScrollView, View } from 'react-native'
import { copyText } from './bridge'
import { actions } from './AutomationControls'
import {
    backToSecret,
    closeSecret,
    howToCallHint,
    leaveSecretWords,
    markSecretCopied,
    secretTitle,
    secretWords,
    type SecretHold,
} from './routineDraft'
import { useTheme } from './theme'
import { useEditorExit, type Guard } from './useEditorExit'
import { Button, Problem, T, s } from './ui'

export function CallAddress({ address, onCopy }: { address: string; onCopy?: () => void }) {
    const [status, report] = useState('')
    return (
        <View style={s.group}>
            <T kind="name">Call address</T>
            <T kind="mono" select>
                {address}
            </T>
            <Button
                title="Copy address"
                press={async () => {
                    try {
                        await copyText(address)
                        onCopy?.()
                        report('Address copied.')
                    } catch {
                        report('Select the address above and copy it manually.')
                    }
                }}
            />
            {!!status && <T kind="sub">{status}</T>}
        </View>
    )
}

export default function RoutineSecret({
    initial,
    guard,
    clear,
    signed,
}: {
    initial: SecretHold
    guard: Guard
    clear: () => void
    signed: boolean
}) {
    const c = useTheme()
    const [hold, set] = useState(initial)
    const [error, fail] = useState(false)
    const [busy, lock] = useState(false)
    const { leave, discard } = useEditorExit(guard, !hold.copied, busy, clear, () =>
        set(closeSecret(hold).hold),
    )
    const revealed = hold.revealed
    if (!revealed) return null
    async function copy() {
        if (!revealed || busy) return
        lock(true)
        try {
            await copyText(revealed.secret)
            set(markSecretCopied(hold))
            fail(false)
        } catch {
            fail(true)
        } finally {
            lock(false)
        }
    }
    const back = () => set(backToSecret(hold))
    return (
        <Inspector
            visible
            accessibilityLabel={secretTitle}
            onRequestClose={() => (hold.askingToLeave ? back() : leave())}
        >
            <ScrollView
                contentInsetAdjustmentBehavior="automatic"
                style={{ backgroundColor: c.base }}
                contentContainerStyle={[s.page, { flexGrow: 1, justifyContent: 'center' }]}
            >
                <View accessibilityViewIsModal style={s.group}>
                    {hold.askingToLeave ? (
                        <>
                            <T kind="title">{leaveSecretWords}</T>
                            <View style={actions}>
                                <Button title="Back to secret" primary press={back} />
                                <Button title="Discard secret" press={discard}>
                                    <T kind="name" color={c.error}>
                                        Discard secret
                                    </T>
                                </Button>
                            </View>
                        </>
                    ) : (
                        <>
                            <T kind="title">{secretTitle}</T>
                            <T>
                                {signed
                                    ? 'Save this signing secret now. It is shown only once.'
                                    : secretWords}
                            </T>
                            <T kind="mono" select>
                                {revealed.secret}
                            </T>
                            {error && (
                                <Problem text="Couldn’t copy. Select the secret above and copy it manually." />
                            )}
                            {hold.copied && <T>Secret copied.</T>}
                            <Button title="Copy secret" primary={!hold.copied} disabled={busy} press={copy} />
                            <CallAddress
                                key={String(hold.copied)}
                                address={revealed.address}
                                onCopy={() => set((current) => ({ ...current, copied: false }))}
                            />
                            <T kind="sub">{signed ? 'Update the sender’s signing secret.' : howToCallHint}</T>
                            <Button
                                title="Close"
                                primary={hold.copied}
                                disabled={busy}
                                press={() => leave()}
                            />
                        </>
                    )}
                </View>
            </ScrollView>
        </Inspector>
    )
}
