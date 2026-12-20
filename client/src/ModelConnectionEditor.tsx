import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import type { Connection, Request } from './client'
import { Choices, useOptions } from './EditorChoices'
import { connectionWrite, keyProviders, type ProviderKind } from './modelConnectionForm'
import { Button, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    connection?: Connection
    cancel: () => void
    saved: (connection: Connection) => void
}

export default function ModelConnectionEditor({ request, connection, cancel, saved }: Props) {
    const providers = useOptions<ProviderKind[]>(request, 'modelProviderKinds', connection ? null : {})
    const kinds = keyProviders(providers.data ?? [])
    const [kind, choose] = useState('')
    const provider = kinds.find((item) => item.kind === kind) ?? kinds[0]
    const [name, rename] = useState('')
    const [address, setAddress] = useState('')
    const [model, setModel] = useState('')
    const [apiKey, setKey] = useState('')
    const [problem, report] = useState('')
    const [saving, setSaving] = useState(false)
    const pending = useRef(false)
    useEffect(() => {
        // Leaving this workspace while saving must not start a test in the old scope.
        return () => {
            pending.current = false
        }
    }, [])

    const keyLabel = connection
        ? 'New API key'
        : provider?.keyRule === 'optional' ? 'API key (optional)' : 'API key'
    const title = connection ? (connection.hasKey ? 'Replace API key' : 'Add API key') : 'Connect a model'
    const submit = connection ? 'Save key and test' : 'Save and test'

    async function save() {
        if (pending.current || (!connection && !provider)) return
        setKey('')
        report('')
        const fields = connectionWrite(
            connection ? { connection, apiKey } : { provider, name, baseUrl: address, defaultModel: model, apiKey },
        )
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
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.page}>
            <T kind="title">{title}</T>
            {connection ? (
                <T>{connection.name}</T>
            ) : providers.loading ? (
                <T>Loading providers…</T>
            ) : providers.notice ?? (provider ? (
                <>
                    <Choices
                        title="Provider"
                        items={kinds.map((item) => ({ value: item.kind, label: item.displayName }))}
                        value={provider.kind}
                        disabled={saving}
                        choose={(next) => {
                            if (next === provider.kind) return
                            choose(next)
                            setAddress('')
                            setKey('')
                            setModel('')
                            report('')
                        }}
                    />
                    <View style={s.group}>
                        <T>Connection name</T>
                        <Input
                            label="Connection name"
                            placeholder=""
                            value={name}
                            onChangeText={rename}
                            editable={!saving}
                        />
                    </View>
                    {provider.addressRule === 'required' && (
                        <View style={s.group}>
                            <T>Server address</T>
                            <Input
                                label="Server address"
                                placeholder=""
                                autoCapitalize="none"
                                autoCorrect={false}
                                keyboardType="url"
                                value={address}
                                onChangeText={setAddress}
                                editable={!saving}
                            />
                            {!!provider.addressHint && <T kind="sub">{provider.addressHint}</T>}
                        </View>
                    )}
                </>
            ) : (
                <T>No providers are available. Ask the server operator to enable one.</T>
            ))}
            {(connection || provider) && (
                <>
                    <View style={s.group}>
                        <T>{keyLabel}</T>
                        <Input
                            label={keyLabel}
                            placeholder=""
                            secureTextEntry
                            autoComplete="off"
                            importantForAutofill="no"
                            autoCapitalize="none"
                            autoCorrect={false}
                            value={apiKey}
                            onChangeText={setKey}
                            editable={!saving}
                        />
                        {!!provider?.keyHint && <T kind="sub">{provider.keyHint}</T>}
                    </View>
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
