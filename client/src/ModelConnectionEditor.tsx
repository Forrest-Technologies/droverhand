import { DiscardChanges } from './AutomationControls'
import { useBackAction } from './bridge'
import { focusControl } from './Feedback'
import { useEditorExit, type Guard } from './useEditorExit'
import { useTheme } from './theme'
import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import type { Connection, Request } from './client'
import { useOptions } from './EditorChoices'
import { connectionWrite } from './modelConnectionForm'
import { Button, Input, Problem, Row, T, s } from './ui'
import ModelSignIn from './ModelSignIn'
import { presetAddress, providerMethod, type ProviderOption } from './providerOptions'

type Props = {
    request: Request
    beforeLeave?: Guard
    connection?: Connection
    personalOnly?: boolean
    cancel: () => void
    saved: (connection: Connection) => void
}

export default function ModelConnectionEditor({ request, connection, cancel, saved, personalOnly, beforeLeave }: Props) {
    const c = useTheme()
    const providers = useOptions<ProviderOption[]>(request, 'modelProviderOptions', connection ? null : {})
    const kinds = (providers.data ?? []).filter((item) => !personalOnly || item.signIn)
    const [selected, choose] = useState<ProviderOption>()
    const [query, search] = useState('')
    const provider = selected ?? (kinds.length === 1 ? kinds[0] : undefined)
    const [blank, fill] = useState('')
    const [name, rename] = useState('')
    const [address, setAddress] = useState('')
    const [model, setModel] = useState('')
    const [apiKey, setKey] = useState('')
    const [problem, report] = useState('')
    const [saving, setSaving] = useState(false)
    const pending = useRef(false)
    const fallback = useRef<Guard['current']>(null)
    const field = useRef<React.ComponentRef<typeof Input>>(null)
    const [asking, ask] = useState(false)
    const changed = !!(apiKey || blank || model)
        || name !== (selected?.preset ? selected.displayName : '')
        || address !== (selected?.address ?? '')
    const { discard } = useEditorExit(beforeLeave ?? fallback, !!beforeLeave && changed, saving, cancel, () => ask(true))
    useBackAction(asking, () => ask(false))
    const asked = useRef(false)
    useEffect(() => {
        if (asked.current && !asking) focusControl(field.current)
        asked.current = asking
    }, [asking])
    useEffect(() => {
        // Leaving this workspace while saving must not start a test in the old scope.
        return () => {
            pending.current = false
        }
    }, [])

    function changeProvider() {
        choose(undefined)
        rename('')
        setAddress('')
        fill('')
        setKey('')
        setModel('')
        report('')
    }

    if (asking) return <DiscardChanges stay={() => ask(false)} discard={discard}>
        Your connection changes haven’t been saved.
    </DiscardChanges>
    if (!connection && !provider) {
        const term = query.trim().toLowerCase()
        const matches = kinds.filter((item) =>
            [item.displayName, providerMethod(item), item.preset].some((value) => value?.toLowerCase().includes(term)))
        return (
            <ScrollView key="picker" keyboardShouldPersistTaps="handled" contentContainerStyle={[s.page, c.settings?.page]}>
                <View style={s.row}>
                    <View style={s.fill}><T kind="title">Choose a provider</T></View>
                    <Button title="Cancel" press={cancel} />
                </View>
                {providers.notice ?? (kinds.length ? (
                    <>
                        <Input label="Search providers" autoCorrect={false} autoCapitalize="none" value={query} onChangeText={search} />
                        {!matches.length && <T>No matching providers.</T>}
                        {matches.map((item) => (
                            <Row key={item.preset ?? item.kind} title={item.signIn ? `Sign in to ${item.displayName}` : item.displayName} detail={item.signIn ? 'Personal account' : providerMethod(item)}
                                press={() => {
                                    choose(item)
                                    rename(item.preset ? item.displayName : '')
                                    setAddress(item.address ?? '')
                                }} />
                        ))}
                    </>
                ) : <T>No providers are available. Ask the server operator to enable one.</T>)}
            </ScrollView>
        )
    }
    if (provider?.signIn) {
        return <ModelSignIn request={request} kind={provider.kind} name={provider.displayName}
            saved={saved} cancel={kinds.length > 1 ? changeProvider : cancel} />
    }

    const resolved = provider?.preset && !provider.local ? presetAddress(provider, blank) : address
    const keyLabel = connection
        ? 'New API key'
        : provider?.keyRule === 'optional' ? 'API key (optional)' : 'API key'
    const title = connection ? (connection.hasKey ? 'Replace API key' : 'Add API key') : 'Connect a model'
    const submit = connection ? 'Save key and test' : 'Save and test'

    async function save() {
        if (pending.current || (!connection && !provider)) return
        if (provider?.blank && !resolved) {
            report('Check the ' + provider.blank.toLowerCase() + '.')
            return
        }
        setKey('')
        report('')
        const fields = connection ? connectionWrite({ connection, apiKey })
            : provider && connectionWrite({ provider, name, baseUrl: resolved, defaultModel: model, apiKey })
        if (!fields) return
        if (!fields.args) {
            report(apiKey ? fields.problem + ' Re-enter your API key.' : fields.problem)
            return
        }
        pending.current = true
        setSaving(true)
        try {
            const result = await request<Connection>(fields.action, fields.args)
            if (pending.current) saved(result)
        } catch (error) {
            // Never echo a rejected credential or an exception from a write.
            const rejected = error && typeof error === 'object' && 'status' in error && error.status === 400
            report(
                rejected
                    ? 'The server rejected these details. Check the fields and re-enter any API key.'
                    : 'Couldn’t confirm the save. Cancel and check the saved connections before trying again.',
            )
            pending.current = false
            setSaving(false)
        }
    }

    return (
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.page, c.settings?.page]}>
            <T kind="title">{title}</T>
            {connection ? (
                <T>{connection.name}</T>
            ) : provider && (
                <>
                    <View style={s.row}>
                        <View style={s.fill}><T kind="name">{provider.displayName}</T></View>
                        {kinds.length > 1 && <Button title="Change provider" disabled={saving} press={changeProvider} />}
                    </View>
                    <View style={s.group}>
                        <T>Connection name</T>
                        <Input
                            ref={field}
                            label="Connection name"
                            placeholder=""
                            value={name}
                            onChangeText={rename}
                            editable={!saving}
                        />
                    </View>
                    {provider.blank && (
                        <View style={s.group}>
                            <T>{provider.blank}</T>
                            <Input label={provider.blank} value={blank} onChangeText={(value) => { fill(value); setKey('') }} editable={!saving}
                                autoCapitalize="none" autoCorrect={false} />
                        </View>
                    )}
                    {provider.preset && !provider.local && !!resolved && <T kind="mono" select>{resolved}</T>}
                    {provider.local && <T kind="sub">The address must be reachable from the DroverHand server.</T>}
                    {provider.addressRule === 'required' && (!provider.preset || provider.local) && (
                        <View style={s.group}>
                            <T>Server address</T>
                            <Input
                                label="Server address"
                                placeholder=""
                                autoCapitalize="none"
                                autoCorrect={false}
                                keyboardType="url"
                                value={address}
                                onChangeText={(value) => { setAddress(value); setKey('') }}
                                editable={!saving}
                            />
                            {!!provider.addressHint && <T kind="sub">{provider.addressHint}</T>}
                        </View>
                    )}
                </>
            )}
            {(connection || provider) && (
                <>
                    {provider?.keyRule !== 'none' && <View style={s.group}>
                        <T>{keyLabel}</T>
                        <Input
                            ref={connection ? field : undefined}
                            label={keyLabel}
                            placeholder=""
                            secureTextEntry
                            autoComplete="off"
                            importantForAutofill="no"
                            autoCapitalize="none"
                            autoCorrect={false}
                            value={apiKey}
                            onChangeText={setKey}
                            editable={!saving && (!provider?.blank || !!resolved)}
                        />
                        {!!provider?.keyHint && <T kind="sub">{provider.keyHint}</T>}
                    </View>}
                    {!connection && (
                        <View style={s.group}>
                            <T>Default model ID (optional)</T>
                            <Input
                                label="Default model ID (optional)"
                                placeholder=""
                                autoCapitalize="none"
                                autoCorrect={false}
                                value={model}
                                onChangeText={setModel}
                                editable={!saving}
                            />
                        </View>
                    )}
                    {!!problem && <Problem text={problem} />}
                    <Button primary title={saving ? 'Saving…' : submit} press={save} disabled={saving} />
                </>
            )}
            <Button title="Cancel" press={cancel} disabled={saving} />
        </ScrollView>
    )
}
