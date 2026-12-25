import { ApprovalDetails } from './ApprovalDetails'
import { Pending } from './Feedback'
import React, { useState } from 'react'
import { View } from 'react-native'
import type { OutreachCard, OutreachFeedback, RuleSuggestion } from './chatCards'
import type { Decision } from './conversationDecisions'
import { useTheme } from './theme'
import { Button, SettingSwitch, T, s } from './ui'

type Controls = {
    disabled: boolean
    busy?: string
    error?: string
    choose: (intent: Decision) => void
}

const row = [s.row, { flexWrap: 'wrap' as const }]
const action = { maxWidth: '100%' as const }

function Response({ busy, error }: Controls) {
    const c = useTheme()
    if (busy) return <Pending>{busy}</Pending>
    if (error)
        return (
            <View accessibilityRole="alert">
                <T color={c.error}>{error}</T>
            </View>
        )
    return null
}

const approvalState = {
    approved: 'Draft approved',
    denied: 'Draft denied',
    closed: 'Approval closed',
    pending: 'Review draft',
}

export function Outreach({
    card,
    settings,
    ...controls
}: Controls & { card: OutreachCard; settings?: React.ReactNode }) {
    const c = useTheme()
    const { disabled, choose } = controls
    const draft = card.kind === 'draft_ready' && card.approval
    function feedback(value: OutreachFeedback, label: string) {
        const selected = card.feedback === value
        return (
            <Button
                title={selected ? 'Clear feedback for “' + label + '”' : label}
                active={selected}
                disabled={disabled}
                style={action}
                press={() => choose({ action: 'feedback', feedback: selected ? null : value })}
            >
                <T>{selected ? label + ' ×' : label}</T>
            </Button>
        )
    }
    if (card.state === 'dismissed') return <T kind="sub">Reminder dismissed</T>
    if (card.introduction)
        return (
            <View style={[s.panel, { backgroundColor: c.card }]}>
                {!card.introduction.on && <T kind="sub">Background work is off.</T>}
                <View style={row}>
                    {settings}
                    {card.introduction.on && (
                        <Button
                            title="Turn off background work"
                            disabled={disabled}
                            style={action}
                            press={() => choose({ action: 'initiativeOff' })}
                        >
                            <T>Turn off</T>
                        </Button>
                    )}
                </View>
                <Response {...controls} />
            </View>
        )
    if (card.watching) {
        if (!card.watching.length) return null
        return (
            <View style={[s.panel, { backgroundColor: c.card }]}>
                {card.watching
                    .filter(source => !source.on)
                    .map(({ kind }) => (
                        <T key={kind} kind="sub">
                            Your {kind} isn’t being checked.
                        </T>
                    ))}
                <View style={row}>
                    {card.watching.map(({ kind, on }) => (
                        <Button
                            key={kind}
                            title={on ? 'Stop checking my ' + kind : 'Check my ' + kind + ' again'}
                            disabled={disabled}
                            style={action}
                            press={() => choose({ action: 'watch', kind, on: !on })}
                        />
                    ))}
                </View>
                <Response {...controls} />
            </View>
        )
    }
    return (
        <View style={[s.panel, { backgroundColor: c.card }]}>
            {draft && (
                <>
                    <T kind="name">{approvalState[draft.state]}</T>
                    <ApprovalDetails key={draft.toolCallId} raw={draft.arguments} />
                    {draft.state === 'pending' && (
                        <View style={row}>
                            <Button
                                title="Deny"
                                disabled={disabled}
                                style={action}
                                press={() => choose({ action: 'approve', approve: false })}
                            />
                            <Button
                                title="Approve once"
                                disabled={disabled}
                                style={[action, { backgroundColor: c.over }]}
                                press={() => choose({ action: 'approve', approve: true })}
                            />
                            {card.draftThreadId && (
                                <Button
                                    title="Open side chat"
                                    disabled={disabled}
                                    style={action}
                                    press={() => choose({ action: 'open' })}
                                />
                            )}
                        </View>
                    )}
                </>
            )}
            <View style={row}>
                <T kind="sub">Feedback</T>
                {feedback('useful', 'Useful')}
                {feedback('less_of_this', 'Less of this')}
            </View>
            {card.kind === 'open_loop' && (
                <View style={row}>
                    <Button
                        title="Not now"
                        disabled={disabled}
                        style={action}
                        press={() => choose({ action: 'dismiss', stopReminding: false })}
                    />
                    <Button
                        title="Stop reminding me about this"
                        disabled={disabled}
                        style={action}
                        press={() => choose({ action: 'dismiss', stopReminding: true })}
                    />
                </View>
            )}
            <Response {...controls} />
        </View>
    )
}

const reasons = {
    bot_removed: 'The bot was removed.',
    no_longer_editor: 'You can no longer edit these rules.',
    judged_rules_off: 'Judged rules are turned off.',
}

export function SuggestedRule({
    rule,
    text,
    ...controls
}: Controls & {
    rule: RuleSuggestion
    text: string
}) {
    const c = useTheme()
    const [allBots, setAllBots] = useState(false)
    const [reconsider, review] = useState(false)
    const { choose, disabled } = controls
    if (rule.status === 'added')
        return (
            <T kind="sub">
                {rule.allBots ? 'Rule added for all bots in this space.' : 'Rule added for this bot.'}
            </T>
        )
    if (rule.status === 'closed')
        return <T kind="sub">Suggestion closed. {rule.closedReason && reasons[rule.closedReason]}</T>
    if (rule.status === 'declined' && !reconsider)
        return (
            <View style={row}>
                <T kind="sub">Rule declined</T>
                <Button title="Review again" disabled={disabled} style={action} press={() => review(true)} />
            </View>
        )
    const scope = 'Apply to all bots in this space'
    return (
        <View style={[s.panel, { backgroundColor: c.card }]}>
            <T kind="name">Suggested rule</T>
            {text.trim() !== rule.sentence && <T select>{rule.sentence}</T>}
            <T kind="sub">{rule.whatItDoes}</T>
            <View style={s.row}>
                <View style={s.fill}>
                    <T>{scope}</T>
                </View>
                <SettingSwitch
                    accessibilityLabel={scope}
                    value={allBots}
                    disabled={disabled}
                    onValueChange={setAllBots}
                />
            </View>
            <View style={row}>
                <Button
                    title={allBots ? 'Add for all bots' : 'Add for this bot'}
                    style={[action, { backgroundColor: c.over }]}
                    disabled={disabled}
                    press={() => choose({ action: 'add', allBots })}
                />
                {reconsider ? (
                    <Button
                        title="Cancel"
                        disabled={disabled}
                        style={action}
                        press={() => {
                            review(false)
                            setAllBots(false)
                        }}
                    />
                ) : (
                    <Button
                        title="Decline"
                        disabled={disabled}
                        style={action}
                        press={() => choose({ action: 'decline' })}
                    />
                )}
            </View>
            <Response {...controls} />
        </View>
    )
}
