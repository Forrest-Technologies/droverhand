import React, { useState } from 'react'
import { View } from 'react-native'
import {
    bodyFromRule,
    maxSentenceLength,
    type BotRule,
    type BotRuleBody,
    type BotRuleOptions,
    type SentenceReading,
    type TryRulesResult,
} from './botRules'
import { allowedEffects, atTool, draftProblem, effects, moments, sentence } from './ruleDraft'
import { deviceZone } from './routineSchedule'
import RuleConditions from './RuleConditions'
import { actions, type EditorProps, Field, options, Pick, useDraftExit } from './AutomationControls'
import { useOptions } from './EditorChoices'
import { Button, Problem, T, s, Row } from './ui'
import { useTheme } from './theme'
import type { Request } from './client'

function starter(quiet: boolean): BotRuleBody {
    return {
        name: quiet ? 'Quiet hours' : 'Ask before changes',
        enabled: true,
        checkpoint: 'before_tool',
        effect: quiet ? 'block' : 'ask',
        conditions: [
            { kind: 'tool_kind', toolKinds: ['write', 'critical'] },
            ...(quiet ? [{ kind: 'time_is', from: '22:00', to: '07:00', timeZone: deviceZone() }] : []),
        ],
    }
}

export function RuleTrial({
    request,
    bot,
    checkpoint,
    draft,
    id,
}: {
    request: Request
    bot: string
    checkpoint: string
    draft?: BotRuleBody
    id?: string
}) {
    const [sample, write] = useState('')
    const [tool, name] = useState('')
    const [answer, receive] = useState<TryRulesResult>()
    const [error, fail] = useState('')
    const [busy, wait] = useState(false)
    const json = atTool(checkpoint)
    async function check() {
        if (busy) return
        if (json && sample.trim()) {
            try {
                JSON.parse(sample)
            } catch {
                fail('Enter valid JSON for the tool sample.')
                return
            }
        }
        wait(true)
        fail('')
        receive(undefined)
        try {
            receive(
                await request<TryRulesResult>('tryRules', {
                    bot,
                    checkpoint,
                    ...(draft && { draft, draftRuleId: id }),
                    ...(json ? { tool, json: sample } : { text: sample }),
                }),
            )
        } catch {
            fail('Couldn’t try these rules. Check the sample and try again.')
        } finally {
            wait(false)
        }
    }
    return (
        <View style={s.group}>
            <T kind="sub">
                {draft ? 'Tests this draft as on with the other rules.' : 'Tests the rules currently on.'} Use
                sample data only. A decision model may read it. No tool runs.
            </T>
            {json && (
                <Field
                    label="Tool name"
                    value={tool}
                    autoCapitalize="none"
                    editable={!busy}
                    onChangeText={(value) => {
                        name(value)
                        receive(undefined)
                        fail('')
                    }}
                />
            )}
            <Field
                label={
                    json
                        ? checkpoint === 'before_tool'
                            ? 'Sample inputs (JSON)'
                            : 'Sample result (JSON)'
                        : 'Sample text'
                }
                multiline
                value={sample}
                editable={!busy}
                maxLength={20000}
                autoCorrect={false}
                autoCapitalize="none"
                onChangeText={(value) => {
                    write(value)
                    receive(undefined)
                    fail('')
                }}
            />
            <Button
                title={busy ? 'Checking sample…' : 'Check sample'}
                disabled={busy || !(sample.trim() || (json && tool.trim()))}
                press={check}
            />
            {!!error && <Problem text={error} />}
            {answer && (
                <View style={s.group} accessibilityLiveRegion="polite">
                    <T kind="name">
                        {answer.effect
                            ? [answer.ruleName, effects[answer.effect] ?? answer.effect]
                                  .filter(Boolean)
                                  .join(' — ')
                            : 'No rule applies to this sample.'}
                    </T>
                    {!!answer.why && <T>{answer.why}</T>}
                    {answer.applied.length > 1 && <T>Applied — {answer.applied.join(', ')}</T>}
                    {!!answer.judgment && (
                        <T>
                            Model check — {answer.judgment}
                            {answer.probability != null
                                ? ' (' + Math.round(answer.probability * 100) + '% chance the rule applies)'
                                : ''}
                        </T>
                    )}
                    {answer.effect === 'redact' && !!(answer.redactedText || answer.redactedJson) && (
                        <T select>{answer.redactedText || answer.redactedJson}</T>
                    )}
                    {answer.catchesCommonForms && (
                        <T kind="sub">Text checks catch common forms and can miss a match.</T>
                    )}
                </View>
            )}
        </View>
    )
}

export default function RuleEditor(props: EditorProps & { item?: BotRule }) {
    const { item, request, bot, review } = props
    const c = useTheme()
    const settings = useOptions<BotRuleOptions>(request, 'ruleOptions', { bot })
    const [body, set] = useState<BotRuleBody | undefined>(() => item && bodyFromRule(item))
    const [line, write] = useState('')
    const [note, explain] = useState('')
    const [busy, wait] = useState(false)
    const [error, fail] = useState('')
    const [trial, show] = useState(false)
    const changed =
        !!line || (!!body && (!item || JSON.stringify(body) !== JSON.stringify(bodyFromRule(item))))
    const exit = useDraftExit(props, changed)
    async function read() {
        if (busy) return
        wait(true)
        fail('')
        try {
            const result = await request<SentenceReading>('readRuleSentence', { bot, sentence: line })
            set(result.draft)
            explain(result.note ?? '')
        } catch {
            fail('Couldn’t read this rule. Try a shorter sentence or build it yourself.')
        } finally {
            wait(false)
        }
    }
    function save(rule: BotRuleBody) {
        review({
            title: item ? 'Save rule changes?' : 'Create this rule?',
            action: item ? 'Save rule' : 'Create rule',
            summary: [
                rule.name,
                sentence(rule),
                rule.enabled ? 'Applies to this bot immediately.' : 'This rule will stay off.',
            ].join('\n\n'),
            save: async () => {
                if (item) {
                    const latest = await request<BotRule[]>('rules', { bot })
                    if (JSON.stringify(latest.find((row) => row.id === item.id)) !== JSON.stringify(item))
                        throw new Error(
                            'The rule changed. Cancel and reload the list before editing it again.',
                        )
                }
                const result = await request<BotRule>(item ? 'updateRule' : 'createRule', {
                    bot,
                    rule,
                    ruleId: item?.id,
                })
                props.select(result.id)
                return 'Rule saved.'
            },
        })
    }
    function update(edit: Partial<BotRuleBody>) {
        if (!body) return
        show(false)
        set({ ...body, ...edit })
    }
    const choices = body ? allowedEffects(body) : []
    const problem = body ? draftProblem(body, settings.data) : ''
    const offer = settings.data?.sentenceRules
    return (
        <>
            <T kind="chatName">
                {item ? 'Edit rule for ' : 'New rule for '}
                {props.name}
            </T>
            {settings.notice}
            {!body ? (
                <>
                    {offer === 'available' ? (
                        <>
                            <Field
                                label="Describe a rule"
                                placeholder="What should the bot check?"
                                value={line}
                                maxLength={maxSentenceLength}
                                editable={!busy}
                                onChangeText={(value) => {
                                    write(value)
                                    fail('')
                                }}
                            />
                            <T kind="sub">
                                The decision model turns one sentence into a draft you can change.
                            </T>
                            <Button
                                title={busy ? 'Reading…' : 'Draft from sentence'}
                                primary
                                disabled={busy || !line.trim()}
                                press={read}
                            />
                            {!!error && <Problem text={error} />}
                        </>
                    ) : (
                        offer && (
                            <T kind="sub">
                                {offer === 'turned_off'
                                    ? 'Sentence rules are off on this server.'
                                    : 'This space needs a decision model for sentence rules.'}{' '}
                                Choose a starter or build your own.
                            </T>
                        )
                    )}
                    <View style={s.group}>
                        <T kind="name">Choose a starting point</T>
                        <View style={{ backgroundColor: c.panel, borderRadius: s.panel.borderRadius }}>
                            <Row
                                title="Ask before changes"
                                detail="Review writes and critical actions"
                                icon="›"
                                press={busy ? undefined : () => set(starter(false))}
                            />
                            <Row
                                title="Quiet hours"
                                detail="Block changes overnight"
                                icon="›"
                                press={busy ? undefined : () => set(starter(true))}
                            />
                            <Row
                                title="Build your own"
                                detail="Choose a check and an action"
                                icon="›"
                                press={
                                    busy
                                        ? undefined
                                        : () => set({ ...starter(false), name: '', conditions: [] })
                                }
                            />
                        </View>
                    </View>
                </>
            ) : (
                <>
                    {!!note && <T>{note}</T>}
                    <Field
                        label="Rule name"
                        value={body.name}
                        maxLength={100}
                        onChangeText={(name) => update({ name })}
                    />
                    <Pick
                        title="When"
                        items={options(moments)}
                        value={body.checkpoint}
                        choose={(checkpoint) => update({ checkpoint })}
                    />
                    <RuleConditions
                        body={body}
                        settings={settings.data}
                        change={(conditions) => update({ conditions })}
                    />
                    <Pick
                        title="Then"
                        value={choices.includes(body.effect) ? body.effect : 'Choose an action'}
                        items={choices.map((value) => ({ value, label: effects[value] }))}
                        choose={(effect) => update({ effect })}
                    />
                    {problem ? (
                        <Problem text={problem} />
                    ) : (
                        <>
                            <T>{sentence(body)}</T>
                            <Button
                                title={trial ? 'Close sample' : 'Try this draft'}
                                press={() => show(!trial)}
                            />
                            {trial && (
                                <RuleTrial
                                    bot={bot}
                                    request={request}
                                    checkpoint={body.checkpoint}
                                    draft={body}
                                    id={item?.id}
                                />
                            )}
                            <Button
                                title="Review rule"
                                primary
                                disabled={!changed}
                                press={() => save(body)}
                            />
                        </>
                    )}
                </>
            )}
            <Button title="Cancel edit" press={exit.close} />
            {exit.prompt}
        </>
    )
}
