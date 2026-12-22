import ConnectionReview from './ConnectionReview'
import React, { useRef, useState } from 'react'
import { Platform, Pressable, Text, View } from 'react-native'
import { actions, Confirmation } from './AutomationControls'
import { type Bot, type Request } from './client'
import type { CrewTool } from './botToolGrants'
import { accessSummary } from './connectionAssignments'
import { FocusTarget } from './Feedback'
import { changeSummary, groupLabels, groupOptions, type GroupChoice, type ToolGroup } from './toolGroups'
import { useTheme } from './theme'
import { Button, Problem, T, s } from './ui'

export default function GroupAccess({
    bot,
    group,
    request,
    busy,
    lock,
    apply,
    reload,
    advanced,
    expand,
}: {
    bot: Bot
    group: ToolGroup
    request: Request
    busy: boolean
    lock: (value: boolean) => void
    apply: (rows: CrewTool[]) => void
    reload: () => void
    advanced: boolean
    expand: (open: boolean) => void
}) {
    const c = useTheme()
    const [choice, choose] = useState<GroupChoice>()
    const [names, showNames] = useState(false)
    const [error, fail] = useState('')
    const sending = useRef(false)
    const connected = group.tools[0].source === 'connection'
    const options = groupOptions(group, true)
    if (!options.length && !connected) return null
    const plan = options.find((option) => option.choice === choice)
    const titles = new Set<string>()
    const duplicates = new Set<string>()
    for (const { tool } of plan?.changes ?? []) {
        if (titles.has(tool.title)) duplicates.add(tool.title)
        titles.add(tool.title)
    }
    const missing = group.tools.filter((tool) => tool.state === 'missing').length
    async function confirm() {
        if (!plan || busy || sending.current) return
        sending.current = true
        lock(true)
        try {
            const rows = await request<CrewTool[]>('grantGroup', {
                bot: bot.id,
                group: group.id,
                choice: plan.choice,
                reviewed: group.tools,
            })
            apply(rows)
        } catch {
            fail('Couldn’t confirm the changes. Reload tools to check access before trying again.')
        } finally {
            choose(undefined)
            sending.current = false
            lock(false)
        }
    }
    if (error)
        return (
            <View style={s.group}>
                <FocusTarget key="failed" label={error}><Problem text={error} /></FocusTarget>
                <Button title="Reload tools" press={reload} />
            </View>
        )
    return (
        <View style={s.group}>
            <FocusTarget label="All tools"><T kind="name">All tools</T></FocusTarget>
            <View style={actions}>
                {options.filter(option => !connected || option.choice !== 'read' && (advanced || option.choice !== 'allow')).map(({ choice, active, disabled }) => (
                    <Pressable
                        key={choice}
                        accessibilityRole="button"
                        accessibilityLabel={groupLabels[choice]}
                        {...(Platform.OS === 'web'
                            ? { 'aria-pressed': active }
                            : {
                                  accessibilityState: {
                                      selected: active,
                                      disabled: busy || disabled || active,
                                  },
                              })}
                        disabled={busy || disabled || active}
                        style={({ pressed }) => [
                            s.button,
                            (active || pressed) && { backgroundColor: c.over },
                        ]}
                        onPress={() => { showNames(false); choose(choice) }}
                    >
                        <Text
                            style={[
                                s.body,
                                {
                                    color: active ? c.live : disabled ? c.sub : c.ink,
                                    textDecorationLine: disabled ? 'line-through' : 'none',
                                },
                            ]}
                        >
                            {groupLabels[choice]}
                        </Text>
                    </Pressable>
                ))}
            </View>
            {connected ? <>
                <T kind="sub">Saved as {accessSummary(group.tools)}. New tools stay off.</T>
                <T kind="sub">Ask follows the bot’s approval settings. Some actions may run without asking.</T>
                {group.tools.some(t => t.needsReview && t.state === 'available') && <>
                    <T color={c.warning}>Changed tools are paused until reviewed.</T>
                    <ConnectionReview connection={group.id} name={group.name} request={request}
                        disabled={busy} primary reload={reload} />
                </>}
                <Button title="Advanced" expanded={advanced} disabled={busy} press={() => expand(!advanced)}
                    style={[s.row, { backgroundColor: c.panel }]}>
                    <View style={s.fill}><T kind="name">Advanced</T></View>
                    <T color={c.intent}>{advanced ? 'Hide tools' : 'Show tools'}</T>
                </Button>
            </> : <T kind="sub">{options.find(option => option.choice === 'read')?.disabled
                ? 'No tools here can be granted read access.'
                : 'Read only turns off tools that can make changes.'}</T>}
            {group.tools.some((tool) => tool.ceiling !== 'allow' || tool.alwaysAsks) && (
                <T kind="sub">Each tool keeps its approval and parent limits.</T>
            )}
            {missing > 0 && <T kind="sub">Unavailable tools stay unchanged.</T>}
            {plan && (
                <Confirmation
                    title={'Change access for ' + bot.name + '?'}
                    summary={group.name + ' — ' + changeSummary(plan.changes)}
                    action="Apply changes"
                    confirm={confirm}
                    cancel={() => choose(undefined)}
                    busy={busy}
                >
                    <T>Changes apply immediately and may affect bots that report to {bot.name}.</T>
                    {group.tools[0].source === 'connection' && <T kind="sub">Only this bot’s direct grants change.</T>}
                    {plan.changes.some(({ grant }) => grant === 'allow') &&
                        <T kind="sub">Allowed tools may run without asking. Rules still apply.</T>}
                    {plan.changes.some(({ grant }) => grant === 'ask') &&
                        <T kind="sub">Ask follows the bot’s approval settings. Some actions may run without asking.</T>}
                    {missing > 0 && <T kind="sub">Unavailable tools stay unchanged.</T>}
                    <View style={actions}>
                        <T kind="name">{plan.changes.length === 1 ? '1 change' : plan.changes.length + ' changes'}</T>
                        {plan.changes.some(({ tool }) => !duplicates.has(tool.title) && tool.title !== tool.name) &&
                            <Button title={names ? 'Hide identifiers' : 'Show identifiers'} expanded={names}
                                press={() => showNames(!names)} />}
                    </View>
                    {plan.changes.map(({ tool, grant }) => (
                        <View key={tool.toolId} style={{
                            borderTopColor: c.line, borderTopWidth: s.bar.borderBottomWidth, paddingTop: s.group.gap,
                        }}>
                            <Text style={[s.name, { color: c.ink }]}>
                                {tool.title} <Text style={[s.body, { color: c.intent,
                                    ...(Platform.OS === 'web' && { whiteSpace: 'nowrap' }),
                                }]}>{tool.grant} → {grant}</Text>
                            </Text>
                            {(names || duplicates.has(tool.title)) && tool.name !== tool.title &&
                                <T kind="mono" color={c.sub} select>{tool.name}</T>}
                            {tool.needsReview && <T color={c.warning}>This tool still needs review.</T>}
                            {tool.alwaysAsks ? <T kind="sub">Always asks for approval</T> :
                                tool.ceiling !== 'allow' && <T kind="sub">Limit from {tool.ceilingBotName || 'parent'} — {tool.ceiling}</T>}
                        </View>
                    ))}
                </Confirmation>
            )}
        </View>
    )
}
