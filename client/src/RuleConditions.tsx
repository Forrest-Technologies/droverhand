import React, { useState } from 'react'
import { View } from 'react-native'
import type { BotRuleBody, BotRuleOptions, RuleCondition } from './botRules'
import { builtins, conditionChoices, conditionLabels, describe, kinds, weekdays } from './ruleDraft'
import { deviceZone } from './routineSchedule'
import { actions, Field, options, Pick } from './AutomationControls'
import { Button, T, s } from './ui'
import { Choices } from './EditorChoices'

function newCondition(kind: string): RuleCondition {
    switch (kind) {
        case 'tool_kind':
            return { kind, toolKinds: ['write', 'critical'] }
        case 'text_holds':
            return { kind, builtin: 'email_address' }
        case 'addresses':
            return { kind: 'not_in_list', entries: [] }
        case 'not_in_list':
            return { kind, argument: 'to, cc, bcc', entries: [] }
        case 'time_is':
            return { kind, from: '22:00', to: '07:00', timeZone: deviceZone() }
        case 'run_exceeds':
            return { kind, counter: 'tool_calls' }
        case 'judged':
            return { kind, statement: '', minConfidence: 0.8 }
        default:
            return { kind }
    }
}

function Fields({
    value: c,
    before,
    patch,
}: {
    value: RuleCondition
    before: boolean
    patch: (edit: Partial<RuleCondition>) => void
}) {
    const kind = c.kind
    const [showArgument, show] = useState(!!c.argument)
    const list = (label: string, field: 'tools' | 'entries') => (
        <Field
            label={label + ' (one per line)'}
            multiline
            autoCapitalize="none"
            autoCorrect={false}
            value={c[field]?.join('\n') ?? ''}
            onChangeText={(text) => patch({ [field]: text.split('\n') })}
        />
    )
    function multiple(labels: Record<string, string>, field: 'toolKinds' | 'weekdays') {
        const selection = c[field] ?? []
        return (
            <View style={actions}>
                {options(labels).map(({ value, label }) => {
                    const active = selection.includes(value)
                    return (
                        <Button
                            key={value}
                            title={label}
                            active={active}
                            press={() =>
                                patch({
                                    [field]: active
                                        ? selection.filter((v) => v !== value)
                                        : [...selection, value],
                                })
                            }
                        >
                            <T>
                                {active ? '✓ ' : ''}
                                {label}
                            </T>
                        </Button>
                    )
                })}
            </View>
        )
    }
    if (kind === 'tool_is') return list('Tool names', 'tools')
    if (kind === 'tool_kind') return multiple(kinds, 'toolKinds')
    if (kind === 'time_is')
        return (
            <>
                <Field label="From (HH:mm)" value={c.from} onChangeText={(from) => patch({ from })} />
                <Field label="To (HH:mm)" value={c.to} onChangeText={(to) => patch({ to })} />
                <Field
                    label="Time zone"
                    value={c.timeZone}
                    autoCapitalize="none"
                    onChangeText={(timeZone) => patch({ timeZone })}
                />
                <T kind="name">Days — {c.weekdays?.length ? 'Selected days' : 'Every day'}</T>
                {multiple(
                    Object.fromEntries(weekdays.map((day) => [day, day[0].toUpperCase() + day.slice(1, 3)])),
                    'weekdays',
                )}
            </>
        )
    if (kind === 'run_exceeds')
        return (
            <>
                <Pick
                    title="Count"
                    items={options({ tool_calls: 'Tool calls', tokens: 'Tokens' })}
                    value={c.counter ?? ''}
                    choose={(counter) => patch({ counter })}
                />
                <Field
                    label="More than"
                    keyboardType="number-pad"
                    value={String(c.limit ?? '')}
                    onChangeText={(text) => {
                        if (/^\d{0,10}$/.test(text)) patch({ limit: text ? Number(text) : undefined })
                    }}
                />
            </>
        )
    if (kind === 'judged')
        return (
            <>
                <Field
                    label="Statement to check"
                    maxLength={200}
                    value={c.statement}
                    onChangeText={(statement) => patch({ statement })}
                />
                <Field
                    label="Minimum confidence (50–99%)"
                    keyboardType="number-pad"
                    value={c.minConfidence === 0 ? '' : String(Math.round((c.minConfidence ?? 0.8) * 100))}
                    onChangeText={(text) => {
                        if (/^\d{0,2}$/.test(text)) patch({ minConfidence: Number(text) / 100 })
                    }}
                />
                <T kind="sub">
                    The decision model can be wrong.{' '}
                    {before
                        ? 'An uncertain check may ask you.'
                        : 'Replies wait for the check before appearing.'}
                </T>
            </>
        )
    const named = kind === 'not_in_list' && c.argument != null
    return (
        <>
            {kind === 'text_holds' && (
                <Pick
                    title="Look for"
                    items={options(builtins)}
                    value={c.builtin ?? ''}
                    choose={(builtin) => patch({ builtin })}
                />
            )}
            {kind === 'text_matches' && (
                <Field
                    label="Regular expression"
                    autoCapitalize="none"
                    autoCorrect={false}
                    value={c.pattern ?? ''}
                    onChangeText={(pattern) => patch({ pattern })}
                />
            )}
            {kind === 'text_contains' && list('Phrases', 'entries')}
            {kind === 'not_in_list' && list(named ? 'Allowed values' : 'Allowed addresses', 'entries')}
            {before && kind !== 'not_in_list' && !showArgument && (
                <Button title="Limit to named inputs" press={() => show(true)} />
            )}
            {(named || showArgument) && (
                <Field
                    label="Input names, separated by commas"
                    value={c.argument ?? ''}
                    autoCapitalize="none"
                    maxLength={200}
                    onChangeText={(argument) => patch({ argument: named ? argument : argument || undefined })}
                />
            )}
            <T kind="sub">
                {named
                    ? 'Checks these inputs exactly. Missing or unlisted values match.'
                    : 'Lookalike letters or text split across inputs may escape a match.'}
            </T>
        </>
    )
}

export default function RuleConditions({
    body,
    settings,
    scope,
    change,
}: {
    body: BotRuleBody
    settings?: BotRuleOptions
    scope: 'bot' | 'space'
    change: (conditions: RuleCondition[]) => void
}) {
    const [adding, add] = useState(false)
    const { conditions } = body
    return (
        <>
            {!conditions.length && <T>No conditions. This rule applies every time.</T>}
            {conditions.map((c, index) => {
                if (scope === 'space' && c.kind === 'judged')
                    return (
                        <View key={index} style={s.group}>
                            <T kind="name">{index ? 'And if' : 'If'} — Model judgment</T>
                            <T>{describe(c)}</T>
                            <T kind="sub">This saved judgment stays unchanged.</T>
                        </View>
                    )
                const key = c.kind === 'not_in_list' && c.argument == null ? 'addresses' : c.kind
                const label = conditionLabels[key] ?? key
                return (
                    <View key={index + key} style={s.group}>
                        <View style={actions}>
                            <View style={s.fill}>
                                <T kind="name">
                                    {index ? 'And if' : 'If'} — {label}
                                </T>
                            </View>
                            <Button
                                icon="×"
                                title={'Remove condition ' + (index + 1) + ', ' + label}
                                press={() => change(conditions.filter((item) => item !== c))}
                            />
                        </View>
                        <Fields
                            value={c}
                            before={body.checkpoint === 'before_tool'}
                            patch={(edit) =>
                                change(conditions.map((item) => (item === c ? { ...c, ...edit } : item)))
                            }
                        />
                    </View>
                )
            })}
            {conditions.length < 10 && (
                <Button
                    title={adding ? 'Cancel adding condition' : 'Add condition'}
                    press={() => add(!adding)}
                />
            )}
            {adding && settings && !settings.writtenPatterns && (
                <T kind="sub">Custom patterns are off on this server.</T>
            )}
            {adding && (
                <Choices
                    title="Condition"
                    value=""
                    disabled={false}
                    items={conditionChoices(body, settings, scope).map((value) => ({
                        value,
                        label: conditionLabels[value],
                    }))}
                    choose={(kind) => {
                        change([...conditions, newCondition(kind)])
                        add(false)
                    }}
                />
            )}
        </>
    )
}
