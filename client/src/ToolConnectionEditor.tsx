import React, { useRef, useState } from 'react'
import { ScrollView, useWindowDimensions, View } from 'react-native'
import { AccessSummary, ConnectionAccess, type Access } from './ConnectionAccess'
import type { Request } from './client'
import { useBackAction } from './bridge'
import { Choices } from './EditorChoices'
import { ApiError } from './http'
import { ToolConnectionProblem, type CatalogTool, type Discovery, type ToolServer } from './toolConnections'
import { feedback, useTheme } from './theme'
import { Button, Input, Problem, SettingSwitch, T, s } from './ui'

export const protocols = [
    { label: 'Automatic', value: 'automatic' },
    { label: 'Session only', value: 'session_only' },
    { label: 'Stateless only', value: 'stateless_only' },
]

type Props = {
    request: Request
    access?: Access
    catalog?: CatalogTool[]
    saving: boolean
    setEdited: (value: boolean) => void
    setSaving: (value: boolean) => void
    prompt: React.ReactNode
    server?: ToolServer
    replace?: boolean
    cancel: () => void
    saved: (server: ToolServer, discovery?: Discovery, settingsChanged?: boolean) => void
}

export default function ToolConnectionEditor({
    request, server, replace, cancel, saved, access, catalog, saving, setSaving, setEdited, prompt,
}: Props) {
    const c = useTheme()
    const { height, fontScale } = useWindowDimensions()
    const pinned = height / fontScale >= feedback.footerRoom
    const [name, rename] = useState('')
    const [url, setUrl] = useState('')
    const [authKind, choose] = useState('none')
    const [headerName, setHeader] = useState('')
    const [headerValue, setValue] = useState('')
    const [signInScope, setScope] = useState('per_user')
    const [registered, register] = useState(false)
    const [clientId, setClient] = useState('')
    const [issuer, setIssuer] = useState('')
    const [clientSecret, setSecret] = useState('')
    const [advanced, expand] = useState(!!server)
    const [protocolMode, setProtocol] = useState(server?.protocolMode ?? 'automatic')
    const [trusted, trustServer] = useState(server?.trust === 'trusted')
    const trust = trusted ? 'trusted' : 'untrusted'
    const [error, fail] = useState('')
    const pending = useRef(false)
    const sameSettings = !!server && !replace && protocolMode === server.protocolMode && trust === server.trust
    const unchanged = sameSettings && !access?.drafts.length
    const edited = server
        ? replace ? !!(headerName || headerValue) : !sameSettings
        : !!(name || url || headerName || headerValue || clientId || issuer || clientSecret)
            || authKind !== 'none' || protocolMode !== 'automatic' || trusted
    React.useLayoutEffect(() => {
        setEdited(edited)
        return () => setEdited(false)
    }, [edited, setEdited])
    useBackAction(true, () => { if (!pending.current) cancel() })

    function clearSecrets() {
        setValue('')
        setSecret('')
    }

    async function save() {
        if (pending.current || unchanged) return
        pending.current = true
        setSaving(true)
        fail('')
        clearSecrets()
        try {
            if (server) {
                const changes = {
                    ...(server.trust !== trust && { trust }),
                    ...(server.protocolMode !== protocolMode && { protocolMode }),
                }
                const updated = sameSettings ? server : replace
                    ? await request<ToolServer>('replaceToolHeader', { connection: server.id, headerName, headerValue })
                    : await request<ToolServer>('updateToolConnection', { connection: server.id, ...changes })
                if (access?.drafts.length) await access.save()
                saved(updated, undefined, !sameSettings)
            } else {
                const result = await request<Discovery>('createToolConnection', {
                    name, url, authKind, trust, protocolMode,
                    ...(authKind === 'header' && { headerName, headerValue, signInScope }),
                    ...(authKind === 'oauth' && { signInScope, registered }),
                    ...(authKind === 'oauth' && registered && { clientId, issuer, clientSecret }),
                })
                saved(result.connection, result)
            }
        } catch (e) {
            const message = e instanceof ToolConnectionProblem || e instanceof ApiError
                ? e.message
                : 'Couldn’t confirm the save. Return to the list and reload before trying again.'
            fail(message + (headerValue || clientSecret ? ' Re-enter the secret to try again.' : ''))
        } finally {
            pending.current = false
            setSaving(false)
        }
    }

    function field(label: string, value: string, change: (value: string) => void, kind?: 'secret' | 'url') {
        return (
            <View style={s.group}>
                <T>{label}</T>
                <Input
                    label={label}
                    placeholder={kind === 'url' ? 'https://' : ''}
                    value={value}
                    onChangeText={change}
                    editable={!saving}
                    keyboardType={kind === 'url' ? 'url' : 'default'}
                    autoCapitalize="none"
                    autoCorrect={false}
                    secureTextEntry={kind === 'secret'}
                    autoComplete="off"
                    importantForAutofill="no"
                    onSubmitEditing={kind === 'secret' ? save : undefined}
                />
            </View>
        )
    }

    const submit = replace ? 'Replace header' : server ? 'Save changes'
        : authKind === 'oauth' ? 'Save connection' : 'Save and discover tools'
    const controls = <>
        {access && <AccessSummary access={access} />}
        <Button title={saving ? 'Saving…' : submit} primary disabled={saving || unchanged || access?.loadingPicks} press={save} />
    </>
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <View style={s.fill}>
                    <T kind="name">{replace ? 'Replace header' : server ? 'Edit connection' : 'Add tool server'}</T>
                    {server && <T kind="sub" one>{server.name}</T>}
                </View>
                <Button title="Cancel" disabled={saving} press={cancel} />
            </View>
            {prompt}
            <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
                {server ? (
                    <>
                        <T kind="mono" select>{server.url}</T>
                        <T kind="sub">{replace
                            ? (server.signInScope === 'space'
                                ? 'This replaces the saved header for everyone in the space. Enter both parts again.'
                                : 'This replaces only your key. Other people keep theirs.')
                            : 'To change the name, address or authentication method, add a new connection.'}</T>
                    </>
                ) : (
                    <>
                        {field('Connection name', name, rename)}
                        {field('MCP server address', url, setUrl, 'url')}
                        <T kind="sub">Everyone in this space can see the address. Keep keys out of it.</T>
                        <View style={s.group}>
                            <T kind="name">Authentication</T>
                            <View style={[s.row, { flexWrap: 'wrap', backgroundColor: c.panel, borderRadius: s.button.borderRadius }]}>
                                {[['none', 'None'], ['header', 'Header'], ['oauth', 'Sign in']].map(([value, label]) => (
                                    <Button key={value} title={label} active={value === authKind} disabled={saving}
                                        style={{ flexGrow: 1 }} press={() => {
                                            if (authKind === value) return
                                            clearSecrets()
                                            fail('')
                                            choose(value)
                                        }} />
                                ))}
                            </View>
                        </View>
                    </>
                )}
                {(replace || authKind === 'header') && (
                    <>
                        {!replace && (
                            <>
                                <Choices title="Whose key is this?" value={signInScope} choose={setScope} disabled={saving}
                                    items={[{ value: 'per_user', label: 'Each person' }, { value: 'space', label: 'One shared key' }]} />
                                <T kind="sub">{signInScope === 'space'
                                    ? 'The space shares this credential. Include any required prefix in the value.'
                                    : 'Each person adds their own key after you save. A shared space does not share one mailbox token.'}</T>
                            </>
                        )}
                        {replace && <T kind="sub">{server?.signInScope === 'space'
                            ? 'This replaces the saved header for everyone in the space. Enter both parts again.'
                            : 'This replaces only your key. Other people keep theirs.'}</T>}
                        {field('Header name', headerName, setHeader)}
                        {field('Header value', headerValue, setValue, 'secret')}
                    </>
                )}
                {authKind === 'oauth' && (
                    <>
                        <Choices title="Who signs in?" value={signInScope} choose={setScope} disabled={saving}
                            items={[{ value: 'per_user', label: 'Each person' }, { value: 'space', label: 'One shared account' }]} />
                        <T kind="sub">{signInScope === 'space'
                            ? 'An admin signs in once. All bots use that account for everyone.'
                            : 'Each person signs in with their own account after you save.'}</T>
                        <View style={s.row}>
                            <View style={s.fill}><T>Use a registered client</T></View>
                            <SettingSwitch accessibilityLabel="Use a registered client" value={registered} disabled={saving}
                                onValueChange={(value) => { register(value); setSecret('') }} />
                        </View>
                        {registered && (
                            <>
                                {field('Client ID', clientId, setClient)}
                                {field('Issuer address', issuer, setIssuer, 'url')}
                                {field('Client secret (optional)', clientSecret, setSecret, 'secret')}
                            </>
                        )}
                    </>
                )}
                {!server && (
                    <Button title="Protocol and trust" active={advanced} disabled={saving}
                        style={s.row} press={() => expand(!advanced)}>
                        <View style={s.fill}>
                            <T kind="name">Protocol and trust</T>
                            {!advanced && <T kind="sub">{protocols.find((p) => p.value === protocolMode)?.label} protocol, {trust}</T>}
                        </View>
                        <T color={c.live}>{advanced ? 'Hide' : 'Change'}</T>
                    </Button>
                )}
                {advanced && !replace && (
                    <>
                        <Choices title="Protocol" value={protocolMode} items={protocols} choose={setProtocol} disabled={saving} />
                        <View style={s.row}>
                            <View style={s.fill}><T kind="name">Trust read-only hints</T></View>
                            <SettingSwitch accessibilityLabel="Trust read-only hints" value={trusted}
                                disabled={saving} onValueChange={trustServer} />
                        </View>
                        <T kind="sub">Only enable this if you trust the server to identify tools that cannot change data.</T>
                    </>
                )}
                {access && <ConnectionAccess access={access} catalog={catalog} disabled={saving} />}
                {server && !replace && !access && <T kind="sub">Bot access is available after sign-in and successful tool discovery.</T>}
                {!!error && <Problem text={error} />}
                {!pinned && controls}
            </ScrollView>
            {pinned && <View style={[s.page, c.settings && { maxWidth: c.settings.page.maxWidth }, { borderTopWidth: s.bar.borderBottomWidth, borderColor: c.line }]}>
                {controls}
            </View>}
        </View>
    )
}
