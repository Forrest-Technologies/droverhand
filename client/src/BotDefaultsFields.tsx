import React, { useState } from 'react'
import { View } from 'react-native'
import type { BotDefaultsSetting, BotDefaultsState } from './botDefaults'
import { effectiveForm, limits, voiceSlots, type DefaultsForm } from './botDefaultsForm'
import type { ModelInfo } from './catalog'
import type { Connection, Request } from './client'
import { Choices, useOptions } from './EditorChoices'
import { networks, policies } from './sandboxDraft'
import { Button, Input, SettingSwitch, T, s } from './ui'
import { SlotEditor } from './VoiceEditor'
import type { VoiceOptions } from './voiceOptions'

type Fields = {
    form: DefaultsForm
    connections: ReturnType<typeof useOptions<Connection[]>>
    request: Request
    edit: (patch: Partial<DefaultsForm>) => void
}

export const titles = {
    model: 'Model',
    memory: 'Memory',
    voice: 'Voice',
    sandbox: 'Sandbox',
    limits: 'Run limits',
}

function connectionName(connections: Connection[], id: string) {
    return connections.find(item => item.id === id)?.name ?? id
}

const lock = (changeable: boolean) => changeable ? 'Bots can choose' : 'Locked'

export function summary(setting: BotDefaultsSetting, form: DefaultsForm, connections: Connection[]) {
    const value = effectiveForm(form)
    switch (setting) {
        case 'model':
            return value.modelConnectionId
                ? connectionName(connections, value.modelConnectionId) + ' — ' + (value.model || 'Choose a model')
                : 'Choose when creating a bot'
        case 'memory':
            return (value.memoryEnabled ? 'On' : 'Off') + ' — ' + lock(value.memoryChangeable)
        case 'voice':
            return voiceSlots.map(([key, label]) => {
                const slot = value.voice[key]
                return label + ' — ' + (slot ? [slot.model, slot.voice].filter(Boolean).join(', ') : 'Space voice')
            }).join('\n')
        case 'sandbox':
            return [
                policies[value.sandboxPolicy] ?? value.sandboxPolicy,
                ...(value.sandboxPolicy === 'none' ? [] : [
                    'Network ' + (networks[value.sandboxNetwork] ?? value.sandboxNetwork).toLowerCase(),
                    value.sandboxDesktop ? 'Desktop on' : 'Desktop off',
                ]),
                lock(value.sandboxChangeable),
            ].join(', ')
        case 'limits':
            return [...limits.map(([key, label]) => label + ' — ' + (value[key] || 'Space limit')),
                lock(value.limitsChangeable)].join('\n')
    }
}

export function DefaultsFields(props: Fields & { setting: BotDefaultsSetting; state: BotDefaultsState }) {
    const { setting, form, edit } = props
    if (setting === 'model') return <Model {...props} />
    if (setting === 'voice') return <Voice {...props} />
    const key = `${setting}Changeable` as const
    return (
        <>
            {setting === 'memory' && (
                <Toggle title="Remember people" value={form.memoryEnabled} change={memoryEnabled => edit({ memoryEnabled })} />
            )}
            {setting === 'sandbox' && <Sandbox {...props} />}
            {setting === 'limits' && (
                <>
                    <T kind="sub">Leave a field empty to use the space limit for each run.</T>
                    {limits.map(([name, label]) => (
                        <View key={name} style={s.group}>
                            <T kind="name">{label}</T>
                            <Input
                                label={label}
                                value={form[name]}
                                placeholder="Space limit"
                                keyboardType="number-pad"
                                onChangeText={text => edit({ [name]: text })}
                            />
                        </View>
                    ))}
                </>
            )}
            <View style={s.group}>
                <Toggle
                    title="Allow bots to choose a looser setting"
                    value={form[key]}
                    change={allowed => edit({ [key]: allowed })}
                />
                <T kind="sub">{form[key] ? 'Bots can choose within the space rules.'
                    : setting === 'limits' ? 'These limits apply to every run, including existing bots.'
                    : 'Saving also changes existing bots that exceed this setting.'}</T>
            </View>
        </>
    )
}

function Toggle({ title, value, change, disabled }: {
    title: string
    value: boolean
    change: (value: boolean) => void
    disabled?: boolean
}) {
    return (
        <View style={s.row}>
            <View style={s.fill}><T>{title}</T></View>
            <SettingSwitch accessibilityLabel={title} value={value} disabled={disabled} onValueChange={change} />
        </View>
    )
}

function Sandbox({ form, edit, state }: Fields & { state: BotDefaultsState }) {
    const off = form.sandboxPolicy === 'none'
    const { sandboxNetwork, sandboxDesktop } = effectiveForm(form)
    const open = sandboxNetwork === 'open'
    return (
        <>
            <Choices
                title="Sandbox policy"
                items={['none', 'private', 'subtree'].map(value => ({ value, label: policies[value] }))}
                value={form.sandboxPolicy}
                disabled={false}
                choose={sandboxPolicy => edit({ sandboxPolicy })}
            />
            {form.sandboxPolicy === 'subtree' && <T>Team bots share files and running processes.</T>}
            <Toggle
                title="Open internet"
                disabled={off || (!state.openNetworkAllowed && !open)}
                value={open}
                change={enabled => edit({ sandboxNetwork: enabled ? 'open' : 'off' })}
            />
            <Toggle
                title="Desktop"
                disabled={off || (!state.desktopAllowed && !sandboxDesktop)}
                value={sandboxDesktop}
                change={sandboxDesktop => edit({ sandboxDesktop })}
            />
            {off ? <T kind="sub">Without a sandbox, saving turns off network and desktop access.</T> : (
                <>
                    {!state.openNetworkAllowed && <T>This server blocks open internet access.</T>}
                    {!state.desktopAllowed && <T>This server blocks desktop access.</T>}
                    {open && <T>Open internet lets commands send files and data to public sites.</T>}
                </>
            )}
        </>
    )
}

function Model({ request, form, edit, connections }: Fields) {
    const connection = form.modelConnectionId
    const catalog = useOptions<ModelInfo[]>(request, 'catalog', connection ? { connection } : null)
    return (
        <>
            {connections.notice}
            {connections.data && (
                <Choices
                    title="Model connection"
                    items={[
                        { value: '', label: 'Choose when creating a bot' },
                        ...connections.data.map(item => ({ value: item.id, label: item.name })),
                    ]}
                    value={connection ?? ''}
                    disabled={false}
                    choose={id => {
                        if (id === (connection ?? '')) return
                        const source = connections.data?.find(item => item.id === id)
                        edit({ modelConnectionId: id || null, model: source?.defaultModel ?? null })
                    }}
                />
            )}
            {connections.data?.length === 0 && <T>Add a model connection in Connections first.</T>}
            {connection && (
                <>
                    {connections.data && !connections.data.some(item => item.id === connection) && (
                        <T>The saved connection is unavailable. Choose another or clear the default.</T>
                    )}
                    <T kind="name">Model ID</T>
                    <Input
                        label="Model ID"
                        value={form.model ?? ''}
                        autoCapitalize="none"
                        autoCorrect={false}
                        onChangeText={model => edit({ model })}
                    />
                    {catalog.notice}
                    {!!catalog.data?.length && (
                        <Choices
                            key={connection}
                            title="Saved models"
                            items={catalog.data.map(item => ({
                                value: item.model, label: item.displayName || item.model,
                                detail: item.displayName !== item.model ? item.model : undefined,
                            }))}
                            value={form.model ?? ''}
                            disabled={false}
                            choose={model => edit({ model })}
                        />
                    )}
                </>
            )}
        </>
    )
}

function Voice({ request, form, edit }: Fields) {
    const { data, notice } = useOptions<VoiceOptions>(request, 'voiceOptions', {})
    const [slot, select] = useState<'speak' | 'live'>('speak')
    return (
        <>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                {voiceSlots.map(([key, label]) => (
                    <Button key={key} title={label} active={slot === key} press={() => select(key)} />
                ))}
            </View>
            {notice}
            {data && (
                <SlotEditor
                    key={slot}
                    request={request}
                    slot={data[slot]}
                    preview={{ name: slot, limits: data.limits }}
                    value={form.voice[slot]}
                    disabled={false}
                    change={value => edit({ voice: { ...form.voice, [slot]: value } })}
                />
            )}
        </>
    )
}

export function describe(form: DefaultsForm, field: string, connections: Connection[]) {
    const value = effectiveForm(form)
    switch (field) {
        case 'modelConnectionId': return ['Model connection', value.modelConnectionId ? connectionName(connections, value.modelConnectionId) : 'None']
        case 'model': return ['Model', value.model?.trim() || 'Choose when creating a bot']
        case 'memoryEnabled': return ['Memory', value.memoryEnabled ? 'On' : 'Off']
        case 'memoryChangeable': return ['Memory access', lock(value.memoryChangeable)]
        case 'sandboxPolicy': return ['Sandbox', policies[value.sandboxPolicy] ?? value.sandboxPolicy]
        case 'sandboxNetwork': return ['Network', networks[value.sandboxNetwork] ?? value.sandboxNetwork]
        case 'sandboxDesktop': return ['Desktop', value.sandboxDesktop ? 'On' : 'Off']
        case 'sandboxChangeable': return ['Sandbox access', lock(value.sandboxChangeable)]
        case 'limitsChangeable': return ['Run limits', lock(value.limitsChangeable)]
    }
    for (const [key, label] of voiceSlots) {
        if (field !== 'voice.' + key) continue
        const slot = value.voice[key]
        return [label, slot ? [slot.model, slot.voice, connectionName(connections, slot.connectionId)].filter(Boolean).join(', ') : 'Space voice']
    }
    for (const [key, label] of limits) {
        if (field === key) return [label, value[key].trim() || 'Space limit']
    }
    throw new Error('Unknown bot default.')
}
