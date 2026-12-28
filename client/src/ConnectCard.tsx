import React, { useState } from 'react'
import { Platform, View } from 'react-native'
import { failure, type Request } from './client'
import { Pending } from './Feedback'
import { useTheme } from './theme'
import { Button, Input, Problem, T, s } from './ui'
import type { CatalogEntry, ConnectOffer } from './toolCatalog'
import type { Discovery, SignInStart } from './toolConnections'
import { openToolSignIn } from './toolReturn'

export default function ConnectCard({
    offer, request, manage, connected,
}: {
    offer: ConnectOffer | CatalogEntry
    request: Request
    manage: boolean
    connected?: () => void
}) {
    const c = useTheme()
    const entryId = 'entryId' in offer ? offer.entryId : offer.id
    const host = 'host' in offer ? offer.host : null
    const [busy, setBusy] = useState('')
    const [problem, setProblem] = useState('')
    const [done, setDone] = useState<'connected' | 'declined' | 'sign-in' | 'paste'>()
    const [header, setHeader] = useState('')
    const [headerAsked, askHeader] = useState(false)
    const needsHeader = ('auth' in offer ? offer.auth : '') === 'header'
    const headerHint = 'headerHint' in offer && offer.headerHint ? offer.headerHint : 'Header value'
    async function connect() {
        if (busy) return
        if (needsHeader && !headerAsked) {
            askHeader(true)
            return
        }
        setBusy(host ? `Connecting to ${host}.` : 'Connecting…')
        setProblem('')
        try {
            const result = await request<Discovery>('connectToolCatalog', {
                entry: entryId,
                ...(needsHeader && header ? { headerValue: header } : {}),
            })
            if (result.connection.authKind === 'oauth') {
                const start = await request<SignInStart>('beginToolSignIn', {
                    connection: result.connection.id,
                    native: Platform.OS !== 'web',
                })
                if (start.step === 'redirect') await openToolSignIn(start.url)
                setDone(start.step === 'paste' ? 'paste' : 'sign-in')
            } else {
                setDone('connected')
            }
            connected?.()
        } catch (error) {
            setProblem(failure(error))
        } finally {
            setBusy('')
        }
    }
    return (
        <View style={[s.panel, { backgroundColor: c.card }]} accessibilityLabel={`Add tool server ${offer.name}`}>
            <T kind="name">Add tool server?</T>
            {!!host && <T kind="title">{host}</T>}
            <T kind="name">{offer.name}</T>
            <T>{offer.purpose}</T>
            {!!offer.publisher && <T kind="sub">{offer.publisher}</T>}
            {'reason' in offer && !!offer.reason && <T kind="sub">The bot said: “{offer.reason}”</T>}
            {done === 'declined' && <T>Declined.</T>}
            {done === 'connected' && <T color={c.success}>Connected. Choose which tools a bot may use.</T>}
            {done === 'sign-in' && <T>Connected. Sign in to list its tools.</T>}
            {done === 'paste' && <T>Added. To sign in, open Connections, then Tools, and choose {offer.name}.</T>}
            {!!problem && <Problem text={problem} />}
            {busy ? <Pending>{busy}</Pending> : !done && (
                manage ? (
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        {needsHeader && headerAsked && (
                            <Input label={headerHint} value={header} onChangeText={setHeader} secureTextEntry />
                        )}
                        <Button title="Connect" primary press={() => void connect()} />
                        <Button title="Decline" press={() => setDone('declined')} />
                    </View>
                ) : (
                    <T>An owner or admin of this space can connect this tool server.</T>
                )
            )}
        </View>
    )
}
