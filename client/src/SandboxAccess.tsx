import { grantProblem } from './botToolGrants'
import React from 'react'
import { View } from 'react-native'
import { type StagedGrants, sandboxTools, screenTools } from './botSandbox'
import type { loadSandboxEditor } from './botSandboxHandlers'
import { useOptions } from './EditorChoices'
import type { Request } from './client'
import { SettingSwitch, T, s } from './ui'

type Sandbox = Awaited<ReturnType<typeof loadSandboxEditor>>

export default function SandboxAccess({
    request,
    bot,
    disabled,
    staged,
    stage,
}: {
    request: Request
    bot: string
    disabled: boolean
    staged: StagedGrants
    stage: (grants: StagedGrants) => void
}) {
    const { data, notice } = useOptions<Sandbox>(request, 'sandbox', { bot })
    if (!data) return notice
    if (!data.options.available) return <T>This server has no available sandbox provider.</T>
    if (!data.settingsShown) return <T>This bot has no sandbox.</T>
    const names: readonly string[] =
        data.settings.desktop && data.options.desktop ? [...sandboxTools, ...screenTools] : sandboxTools
    const tools = data.tools.filter(
        (tool) => tool.source === 'builtin' && tool.state !== 'missing' && names.includes(tool.name),
    )
    return (
        <>
            <T kind="name">Sandbox access</T>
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
