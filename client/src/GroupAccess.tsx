import React, { useRef, useState } from 'react'
import { Platform, Pressable, Text, View } from 'react-native'
import { actions, Confirmation } from './AutomationControls'
import { type Bot, type Request, failure } from './client'
import type { CrewTool } from './botToolGrants'
import { groupLabels, groupOptions, type GroupChoice, type ToolGroup } from './toolGroups'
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
}: {
    bot: Bot
    group: ToolGroup
    request: Request
    busy: boolean
    lock: (value: boolean) => void
    apply: (rows: CrewTool[]) => void
    reload: () => void
}) {
    const c = useTheme()
    const [choice, choose] = useState<GroupChoice>()
    const [saved, report] = useState(false)
    const [error, fail] = useState('')
    const sending = useRef(false)
    const options = groupOptions(group)
    if (!options.length) return null
    const plan = options.find((option) => option.choice === choice)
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
            report(true)
        } catch (e) {
            fail('Couldn’t confirm the changes. Reload tools before trying again. ' + failure(e))
        } finally {
            choose(undefined)
            sending.current = false
            lock(false)
        }
    }
    if (error)
        return (
            <View style={s.group}>
                <Problem text={error} />
                <Button title="Reload tools" press={reload} />
            </View>
        )
    return (
        <View style={s.group}>
            <T kind="name">All tools</T>
            <View style={actions}>
                {options.map(({ choice, active, disabled }) => (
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
                        onPress={() => choose(choice)}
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
            {options.find((option) => option.choice === 'read')?.disabled ? (
                <T kind="sub">
                    {group.tools[0].source === 'connection'
                        ? 'Read only is unavailable. A tool server’s own claim does not count.'
                        : 'No tools here can be granted read access.'}
                </T>
            ) : (
                <T kind="sub">Read only turns off tools that can make changes.</T>
            )}
            {group.tools.some((tool) => tool.ceiling !== 'allow' || tool.alwaysAsks) && (
                <T kind="sub">Each tool keeps its approval and parent limits.</T>
            )}
            {missing > 0 && <T kind="sub">Unavailable tools stay unchanged.</T>}
            {saved && (
                <View accessibilityLiveRegion="polite">
                    <T>Access saved for {bot.name}.</T>
                </View>
            )}
            {plan && (
                <Confirmation
                    title={'Change access for ' + bot.name + '?'}
                    summary={[
                        group.name + ' — ' + groupLabels[plan.choice],
                        ...plan.changes.map(
                            ({ tool, grant }) =>
                                `${tool.title} (${tool.name}) — ${tool.grant} → ${grant}` +
                                (tool.needsReview ? ' (still needs review)' : ''),
                        ),
                        'Only these tools change. This takes effect immediately and may affect reporting bots.',
                    ].join('\n\n')}
                    action="Apply changes"
                    confirm={confirm}
                    cancel={() => choose(undefined)}
                    busy={busy}
                />
            )}
        </View>
    )
}
