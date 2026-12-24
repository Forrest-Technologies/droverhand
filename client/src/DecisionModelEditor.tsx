import { useTheme } from './theme'
import React, { useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import type { Request } from './client'
import type { DecisionModel, DecisionModelKind, DecisionModelState } from './decisionModel'
import { decisionDraft, decisionWrite, keepsKey } from './decisionModelForm'
import { Choices } from './EditorChoices'
import { Button, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    state: DecisionModelState
    initial: DecisionModelKind
    rekey: boolean
    cancel: () => void
    saved: (connection: DecisionModel) => void
}

export default function DecisionModelEditor({ request, state, initial, rekey, cancel, saved }: Props) {
    const c = useTheme()
    const { connection, kinds } = state
    const [draft, update] = useState(() => decisionDraft(initial, connection))
    const [key, setKey] = useState('')
    const [problem, report] = useState('')
    const [saving, setSaving] = useState(false)
    const pending = useRef(false)
    const { provider, model, destination, price } = draft
    const account = provider.addressRule === 'account'
    const label = provider.addressLabel || (account ? 'Account ID' : 'Server address')
    const reuse = !rekey && keepsKey(draft, connection)
    const optional = !rekey && (reuse || provider.keyRule === 'optional')
    const keyLabel = (provider.keyLabel || 'API key') + (optional ? ' (optional)' : '')
    const choices = provider.modelChoices
    const [custom, setCustom] = useState(!choices.includes(model))

    async function save() {
        if (pending.current) return
        setKey('')
        const write = decisionWrite(draft, connection, key, rekey)
        if (!write.args) {
            report(write.problem + (key ? ' Re-enter your key.' : ''))
            return
        }
        pending.current = true
        setSaving(true)
        report('')
        try {
            saved(await request<DecisionModel>(write.action, write.args))
        } catch (error) {
            // A rejected request may contain the credential. Never display the exception.
            const status = error && typeof error === 'object' && 'status' in error && error.status
            if (status === 400) report('The server rejected these details. Check the fields and re-enter any key.')
            else if (status === 403) report('Only space owners and admins can change this connection.')
            else if (status === 503) report('The server could not save the connection. Try again later.')
            else report('Couldn’t confirm the save. Cancel and reload the decision model before trying again.')
            pending.current = false
            setSaving(false)
        }
    }

    return (
        <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
            {rekey ? (
                <View style={s.group}>
                    <T kind="name">{provider.displayName}</T>
                    <T one select kind="mono">{destination || model}</T>
                </View>
            ) : (
                <>
                    <Choices
                        title="Provider"
                        items={kinds
                            .map((item) => ({ label: item.displayName, value: item.kind }))
                            .sort((a, b) => a.label.localeCompare(b.label))}
                        value={provider.kind}
                        disabled={saving}
                        choose={(value) => {
                            const next = kinds.find((item) => item.kind === value)
                            if (!next || next === provider) return
                            const fresh = decisionDraft(next, connection)
                            update(fresh)
                            setCustom(!next.modelChoices.includes(fresh.model))
                            setKey('')
                            report('')
                        }}
                    />
                    {provider.addressRule !== 'fixed' && (
                        <View style={s.group}>
                            <T>{label}</T>
                            <Input
                                label={label}
                                placeholder=""
                                value={destination}
                                keyboardType={account ? 'default' : 'url'}
                                autoCapitalize="none"
                                autoCorrect={false}
                                editable={!saving}
                                onChangeText={(destination) => {
                                    update({ ...draft, destination })
                                    setKey('')
                                }}
                            />
                        </View>
                    )}
                    {!!choices.length && (
                        <Choices
                            title="Model"
                            items={[...choices.map((value) => ({ label: value, value })), { label: 'Other model', value: '' }]}
                            value={custom ? '' : model}
                            disabled={saving}
                            choose={(value) => {
                                if (!value && custom) return
                                setCustom(!value)
                                update({ ...draft, model: value })
                            }}
                        />
                    )}
                    {custom && (
                        <View style={s.group}>
                            <T>Model ID</T>
                            <Input
                                label="Model ID"
                                placeholder=""
                                value={model}
                                autoCapitalize="none"
                                autoCorrect={false}
                                editable={!saving}
                                onChangeText={(model) => update({ ...draft, model })}
                            />
                        </View>
                    )}
                    <View style={s.group}>
                        <T>USD per million input tokens (optional)</T>
                        <Input
                            label="USD per million input tokens"
                            placeholder=""
                            value={price}
                            keyboardType="decimal-pad"
                            editable={!saving}
                            onChangeText={(price) => update({ ...draft, price })}
                        />
                    </View>
                </>
            )}
            <View style={s.group}>
                <T>{keyLabel}</T>
                <Input
                    label={keyLabel}
                    placeholder=""
                    value={key}
                    secureTextEntry
                    autoComplete="off"
                    importantForAutofill="no"
                    autoCapitalize="none"
                    autoCorrect={false}
                    editable={!saving}
                    onChangeText={setKey}
                    onSubmitEditing={save}
                />
                {reuse && <T kind="sub">Leave blank to keep the saved key.</T>}
            </View>
            {connection?.status === 'ready' && (
                <T kind="sub">Saving pauses use of this model until it passes a new connection test.</T>
            )}
            {!!problem && <Problem text={problem} />}
            <Button
                primary
                title={saving ? 'Saving…' : rekey ? 'Save key' : 'Save decision model'}
                disabled={saving}
                press={save}
            />
            <Button title="Cancel" disabled={saving} press={cancel} />
        </ScrollView>
    )
}
