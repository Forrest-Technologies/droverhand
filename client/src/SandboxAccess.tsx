import { grantProblem } from './botToolGrants'
import React from 'react'
import { View } from 'react-native'
import { type StagedGrants, maxAllowedHosts, sandboxTools, screenTools } from './botSandbox'
import type { loadSandboxEditor } from './botSandboxHandlers'
import { Choices } from './EditorChoices'
import { networks, policies, offersMemory, sandboxChoices, type SandboxFields, type sandboxDraft } from './sandboxDraft'
import type { Bot } from './client'
import type { BotDefinition, DefinitionLocks } from './botDefinition'
import { Button, Input, SettingSwitch, T, s } from './ui'

export type Sandbox = Awaited<ReturnType<typeof loadSandboxEditor>>

export default function SandboxAccess({
    data,
    saved,
    bots,
    locks,
    draft,
    fields,
    change,
    disabled,
    staged,
    stage,
}: {
    data: Sandbox
    saved: BotDefinition
    bots: Bot[]
    locks?: DefinitionLocks
    draft: ReturnType<typeof sandboxDraft>
    fields: SandboxFields
    change: (fields: SandboxFields) => void
    disabled: boolean
    staged: StagedGrants
    stage: (grants: StagedGrants) => void
}) {
    const { options } = data
    const { policy, network, desktop, shared } = draft
    const allowed = sandboxChoices(options, locks)
    const settings = saved.sandboxSettings
    const size = fields.size ?? settings.size ?? ''
    const sizes = [
        { value: '', label: 'Server default' },
        ...(options.sizes ?? []).map(item => ({ value: item.name, label: item.label })),
        ...(options.customSize ? [{ value: 'custom', label: 'Custom' }] : []),
    ]
    const others = policy === 'named'
        ? bots.filter((bot) => bot.id !== saved.id).sort((a, b) => a.name.localeCompare(b.name))
        : []
    const teamChange = policy !== saved.sandboxPolicy && (policy === 'subtree' || saved.sandboxPolicy === 'subtree')
    const limited = locks && !locks.sandboxChangeable
    if (!options.available) return <T>Ask the server operator to connect a sandbox provider.</T>
    const names: readonly string[] =
        desktop && allowed.desktop ? [...sandboxTools, ...screenTools] : sandboxTools
    const tools = data.tools.filter(
        (tool) => tool.source === 'builtin' && tool.state !== 'missing' && names.includes(tool.name),
    )
    return (
        <>
            {locks && (
                <T kind="sub">
                    {limited ? 'Space limit' : 'Space default'} — {policies[locks.sandboxPolicy]}
                    {locks.sandboxPolicy !== 'none' &&
                        ', network ' + (networks[locks.sandboxNetwork] ?? locks.sandboxNetwork).toLowerCase() +
                        (locks.sandboxDesktop ? ', desktop on' : ', desktop off')}
                </T>
            )}
            {!allowed.policies.includes(policy) && <T>Current policy unavailable — {policies[policy]}</T>}
            {allowed.policies.length === 1 && policy === 'none' ? (
                <T>This space keeps sandboxes off. An admin can change this in Bot defaults.</T>
            ) : (
                <Choices
                    title="Sandbox policy"
                    items={allowed.policies.map((value) => ({ value, label: policies[value] }))}
                    value={policy}
                    disabled={disabled}
                    choose={(value) => {
                        if (value === 'none') stage({})
                        change({ sandboxPolicy: value })
                    }}
                />
            )}
            {teamChange && <T>Saving replaces affected team sandboxes. Files won’t move to the new sandbox.</T>}
            {policy === 'subtree' && <T>Team bots with this policy share files and running processes.</T>}
            {policy === 'named' && (
                <>
                    <T>Selected bots work in this bot’s sandbox, with its files, running processes, network and desktop. Each still needs its own sandbox tools.</T>
                    {others.length ? (
                        <Choices
                            title="Share with"
                            items={others.map((bot) => ({ value: bot.id, label: bot.name, detail: '@' + bot.handle }))}
                            value={shared}
                            disabled={disabled}
                            choose={(id) =>
                                change({
                                    sandboxSharedWith: shared.includes(id)
                                        ? shared.filter((item) => item !== id)
                                        : [...shared, id],
                                })
                            }
                        />
                    ) : (
                        <T>There are no other bots to choose. Add one in Crew to share this sandbox.</T>
                    )}
                </>
            )}
            {policy !== 'none' && (
                <>
                    {!allowed.networks.includes(network) && (
                        <T>Current network unavailable — {networks[network]}. Choose a supported network.</T>
                    )}
                    {allowed.networks.length === 1 && network === allowed.networks[0] ? (
                        <T>Network — {networks[network]} (fixed)</T>
                    ) : (
                        <Choices
                            title="Network"
                            value={network}
                            items={allowed.networks.map((value) => ({ value, label: networks[value] }))}
                            disabled={disabled}
                            choose={(value) => change({ network: value })}
                        />
                    )}
                    {network === 'open' && allowed.networks.includes(network) && (
                        <T>Open internet lets commands send files and data to public sites.</T>
                    )}
                    {network === 'allowlist' && (
                        <View style={s.group}>
                            <T kind="name">Allowed hosts</T>
                            <T kind="sub">
                                Enter up to {maxAllowedHosts} host names, one per line. Trusted hosts are also allowed.
                            </T>
                            <Input
                                label="Allowed hosts"
                                placeholder=""
                                multiline
                                autoCapitalize="none"
                                autoCorrect={false}
                                editable={!disabled}
                                value={fields.allowedHosts ?? settings.allowedHosts.join('\n')}
                                onChangeText={(allowedHosts) => change({ allowedHosts })}
                            />
                        </View>
                    )}
                    <View style={s.group}>
                        <T kind="name">Idle timeout (minutes)</T>
                        <Input
                            label="Idle timeout (minutes)"
                            placeholder={'1–' + options.maxIdleMinutes}
                            keyboardType="number-pad"
                            editable={!disabled}
                            value={fields.idleTimeoutMinutes ?? String(settings.idleTimeoutMinutes ?? '')}
                            onChangeText={(idleTimeoutMinutes) => change({ idleTimeoutMinutes })}
                        />
                        <T kind="sub">Leave blank for the server default.</T>
                    </View>
                    {(sizes.length > 1 || settings.size) && (
                        <View style={s.group}>
                            <Choices title="Sandbox size" items={sizes} value={size} disabled={disabled}
                                choose={size => change({ size })} />
                            {!sizes.some(item => item.value === size) && <T>Saved size unavailable — {size}</T>}
                            {size === 'custom' && options.customSize && <>
                                <T kind="name">CPU cores</T>
                                <Input label="CPU cores" keyboardType="number-pad" editable={!disabled}
                                    value={fields.cpu ?? String(settings.cpu ?? '')} onChangeText={cpu => change({ cpu })} />
                                {offersMemory(options) && <>
                                    <T kind="name">Memory in MB (optional)</T>
                                    <Input label="Memory in MB" keyboardType="number-pad" editable={!disabled}
                                        value={fields.memoryMb ?? String(settings.memoryMb ?? '')}
                                        onChangeText={memoryMb => change({ memoryMb })} />
                                </>}
                            </>}
                            <T kind="sub">Size applies when a sandbox is created. A shared sandbox uses its owner’s settings.</T>
                        </View>
                    )}
                    {allowed.desktop || desktop ? (
                        <View style={s.row}>
                            <View style={s.fill}>
                                <T kind="name">Desktop</T>
                                <T kind="sub">
                                    {!allowed.desktop && 'Desktop is no longer available. '}
                                    Saving a desktop change replaces the sandbox and deletes its files.
                                </T>
                            </View>
                            <SettingSwitch
                                accessibilityLabel="Desktop"
                                value={desktop}
                                disabled={disabled}
                                onValueChange={(value) => {
                                    if (!value) {
                                        const next = { ...staged }
                                        for (const tool of tools) {
                                            if (screenTools.some((name) => name === tool.name)) delete next[tool.toolId]
                                        }
                                        stage(next)
                                    }
                                    change({ desktop: value })
                                }}
                            />
                        </View>
                    ) : desktop !== settings.desktop ? (
                        <T>Saving without a desktop replaces the sandbox and deletes its files.</T>
                    ) : (
                        <T kind="sub">{options.desktop ? 'This space keeps desktop access off.' : 'This server has no desktop support.'}</T>
                    )}
                    <SandboxGrants {...{ data, tools, staged, stage, disabled }} />
                </>
            )}
        </>
    )
}

function SandboxGrants({
    data,
    tools,
    staged,
    stage,
    disabled,
}: {
    data: Sandbox
    tools: Sandbox['tools']
    staged: StagedGrants
    stage: (grants: StagedGrants) => void
    disabled: boolean
}) {
    return (
        <>
            <T kind="name">Sandbox access</T>
            {!!Object.keys(staged).length && (
                <Button title="Clear pending grants" disabled={disabled} press={() => stage({})} />
            )}
            {data.status?.hasSandbox && <T kind="sub">Sandbox is {data.status.state}</T>}
            {!!data.gitLine && <T kind="sub">{data.gitLine}</T>}
            {!tools.length ? (
                <T>No sandbox tools are available.</T>
            ) : (
                <>
                    <T kind="sub">
                        New permissions take effect after Save. Change existing grants in Tool permissions.
                    </T>
                    {tools.map((tool) => {
                        const next = tool.alwaysAsks || tool.ceiling === 'ask' ? 'ask' : 'allow'
                        const blocked = tool.setup || grantProblem(tool, next)
                        const detail =
                            tool.grant !== 'off'
                                ? tool.grant === 'ask'
                                    ? 'Asks first'
                                    : 'Allowed'
                                : blocked || (next === 'ask' ? 'Ask first' : 'Allow')
                        return (
                            <View key={tool.toolId} style={[s.row, { minHeight: s.button.minHeight }]}>
                                <View style={s.fill}>
                                    <T>{tool.title}</T>
                                    <T kind="sub">{staged[tool.toolId] ? detail + ' on save' : detail}</T>
                                </View>
                                {tool.grant === 'off' && !blocked && (
                                    <SettingSwitch
                                        accessibilityLabel={detail + ' — ' + tool.title}
                                        disabled={disabled}
                                        value={!!staged[tool.toolId]}
                                        onValueChange={(on) => {
                                            const changes = { ...staged }
                                            if (on) changes[tool.toolId] = next
                                            else delete changes[tool.toolId]
                                            stage(changes)
                                        }}
                                    />
                                )}
                            </View>
                        )
                    })}
                </>
            )}
        </>
    )
}
