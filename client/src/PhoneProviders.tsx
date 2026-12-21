import React, { useState } from 'react'
import { View } from 'react-native'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import type { PhoneConnection, PhoneConnectionKind, PhoneConnectionsView, PhoneConnectionTest } from './phoneConnections'
import { RemoveService, ServiceScreen, type ServiceProps, useServiceAction } from './ServiceScreen'
import { useTheme } from './theme'
import { Button, Input, Row, T, s } from './ui'
import type { VoiceOptions, VoiceSlot } from './voiceOptions'
import { sameChoice, slotChoice } from './voiceSettings'
import { SlotEditor } from './VoiceEditor'

const status = { ready: 'Ready', failed: 'Test failed', pending: 'Needs testing' }

export default function PhoneProviders({ request, space, manage, tabs }: ServiceProps) {
    const c = useTheme()
    const list = useOptions<PhoneConnectionsView>(request, 'phoneConnections', {})
    const [provider, open] = useState<string>()
    const [voice, edit] = useState(false)
    const [message, say] = useState('')
    const data = list.data
    const allowed = data?.phoneCallsAllowed
    const canEdit = manage && allowed
    const options = useOptions<VoiceOptions>(request, 'voiceOptions', allowed ? {} : null)
    const slot = options.data?.cellular
    const available = data?.kinds.filter(kind => !data.connections.some(item => item.kind === kind.kind)) ?? []
    function reload() {
        say('')
        list.refresh()
        options.refresh()
    }
    if (data && provider) {
        const connection = data.connections.find(item => item.kind === provider)
        const kind = data.kinds.find(item => item.kind === provider)
        if (kind || connection) return (
            <Provider {...{ request, space, kind, connection }} manage={!!canEdit} back={() => {
                open(undefined)
                list.refresh()
            }} />
        )
    }
    if (voice && canEdit && slot) return (
        <Cellular {...{ request, space, slot }} back={(saved) => {
            edit(false)
            if (saved) {
                say('Cellular voice saved.')
                options.refresh()
            }
        }} />
    )
    return (
        <ServiceScreen {...{ space, tabs }} refresh={reload}>
            <T kind="chatName">Outbound calls</T>
            {list.loading ? <T>Loading phone providers…</T> : list.notice}
            {data && <>
                {!allowed ? <T>Phone calls are turned off on this server.</T>
                    : !manage ? <T>Ask an owner or admin to change phone settings.</T>
                    : <T kind="sub">Test a provider, then grant calling tools to bots in Crew.</T>}
                {data.connections.map(item => (
                    <Row key={item.kind} title={item.displayName} tag={status[item.status]}
                        detail={item.hasKey ? 'Key saved' : 'No key saved'} press={() => open(item.kind)} />
                ))}
                {allowed && !data.connections.length && <T>No phone provider connected.</T>}
                {canEdit && !data.kinds.length && <T>Ask the operator to configure a phone provider.</T>}
                {canEdit && available.map(kind => <Button key={kind.kind} title={'Connect ' + kind.displayName}
                    primary={available.length === 1} press={() => open(kind.kind)} />)}
                {allowed && <>
                    <T kind="chatName">Cellular voice</T>
                    <T kind="sub">For calls through a paired phone. This leaves in-app voice unchanged.</T>
                    {options.notice}
                    {!!message && <T>{message}</T>}
                    {slot ? <View style={[s.panel, { backgroundColor: c.panel }]}>
                        <T kind="name" one>{slot.selected?.automatic || !slot.selected ? 'Automatic' : slot.selected.connectionName}</T>
                        {slot.selected && <T kind="mono" one>{slot.selected.model}</T>}
                        {!!slot.selected?.voice && <T one>{slot.selected.voice}</T>}
                        {manage && (slot.sources.length || slotChoice(slot)
                            ? <Button title="Change cellular voice" press={() => edit(true)} />
                            : <T kind="sub">Connect a live voice model in Models to choose a voice.</T>)}
                    </View> : options.data && <T>Cellular voice is unavailable on this server.</T>}
                </>}
            </>}
        </ServiceScreen>
    )
}

function Provider({ request, space, manage, kind, connection, back }: Omit<ServiceProps, 'tabs'> & {
    kind?: PhoneConnectionKind
    connection?: PhoneConnection
    back: () => void
}) {
    const c = useTheme()
    const [saved, set] = useState(connection)
    const [editing, edit] = useState(!saved)
    const [key, enter] = useState('')
    const { run, busy, feedback, report } = useServiceAction()
    const provider = kind ?? saved
    if (!provider) return null
    const args = { kind: provider.kind }
    function save() {
        enter('')
        void run('Saving key…', () => request<PhoneConnection>(
            saved ? 'replacePhoneConnectionKey' : 'connectPhoneConnection', { ...args, apiKey: key },
        ), item => {
            set(item)
            edit(false)
        }, 'Couldn’t save the key. Check the provider key and try again.')
    }
    return (
        <ServiceScreen space={space} title={provider.displayName} back={busy ? undefined : back}>
            {saved && <View style={[s.panel, { backgroundColor: c.panel }]}>
                <T kind="name" color={saved.status === 'failed' ? c.error : c.ink}>{status[saved.status]}</T>
                {!!saved.testedAt && <T kind="sub">Last tested {new Date(saved.testedAt).toLocaleString()}</T>}
                {saved.status === 'failed' && <T>Check the provider key and test again.</T>}
                {saved.tools.map(tool => <T key={tool} kind="mono" one>{tool}</T>)}
            </View>}
            {feedback}
            {manage && kind && editing ? <>
                <T kind="name">{saved ? 'Replace the saved key for this space' : 'Provider API key'}</T>
                {!!kind.keyHint && <T kind="sub">{kind.keyHint}</T>}
                <Input label="Phone provider key" value={key} onChangeText={enter} editable={!busy}
                    secureTextEntry autoComplete="off" autoCorrect={false} autoCapitalize="none" />
                <Button primary title={saved ? 'Save replacement key' : 'Connect provider'}
                    disabled={busy || !key.trim()} press={save} />
                {saved && <Button title="Cancel" disabled={busy} press={() => {
                    enter('')
                    report('')
                    edit(false)
                }} />}
            </> : manage && saved && <>
                {kind && <>
                    <T kind="sub">Testing checks the key without placing a call.</T>
                    <Button title="Test provider" primary disabled={busy}
                        press={() => run('Testing provider…', () => request<PhoneConnectionTest>('testPhoneConnection', args),
                            result => set(result.connection), 'Couldn’t test the provider. Try again.')} />
                    <Button title="Replace key" disabled={busy} press={() => { report(''); edit(true) }} />
                </>}
                <RemoveService title="Disconnect provider" disabled={busy}
                    warning={'Disconnect ' + saved.displayName + '? This removes its key and stops bots from calling through it.'}
                    remove={() => run('Disconnecting…', () => request('disconnectPhoneConnection', args),
                        back, 'Couldn’t disconnect this provider. Reload and try again.')} />
            </>}
        </ServiceScreen>
    )
}

function Cellular({ request, space, slot, back }: {
    request: Request
    space: string
    slot: VoiceSlot
    back: (saved: boolean) => void
}) {
    const [choice, change] = useState(() => slotChoice(slot))
    const { busy, feedback, run } = useServiceAction()
    return (
        <ServiceScreen space={space} title="Cellular voice" back={busy ? undefined : () => back(false)}>
            <T>Choose the model that receives audio for calls through a paired phone.</T>
            <SlotEditor request={request} spaceSlot="cellular" slot={slot} value={choice} change={change} disabled={busy} />
            {feedback}
            <Button title="Save cellular voice" primary disabled={busy || sameChoice(slotChoice(slot), choice)}
                press={() => run('Saving voice…', () => request('saveCellularVoice', { choice }),
                    () => back(true), 'Couldn’t save the voice. Check the model and try again.')} />
        </ServiceScreen>
    )
}
