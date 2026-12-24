import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useEffect, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { actions, ConfirmationBody } from './AutomationControls'
import type { BotRuleBody, BotRuleOptions } from './botRules'
import { guardBrowserExit } from './bridge'
import type { Request } from './client'
import { RuleFields, RuleStarters } from './RuleEditor'
import { draftProblem, sentence } from './ruleDraft'
import { botCount, impact, spaceBody, spaceRuleFailure } from './spaceRuleDraft'
import type { SpaceRule } from './spaceRulesHandlers'
import { useTheme } from './theme'
import { Button, Problem, Row, SettingSwitch, T, s } from './ui'

const title = 'Rules for all bots'
type Props = { space: string; request: Request }
type Draft = { reviewed?: SpaceRule; rule: BotRuleBody }
type Review = { remove: SpaceRule } | { save: Draft } | { discard: true }

export default function SpaceRules(props: Props) {
    const { panel, choose: selectPanel } = useSettings()
    return (
        <>
            <Row title={title} detail={props.space} press={() => selectPanel('rules')} />
            {panel === 'rules' && <Panel {...props} close={() => selectPanel()} />}
        </>
    )
}

function Panel({ space, request, close }: Props & { close: () => void }) {
    const c = useTheme()
    const [data, loaded] = useState<{ rules: SpaceRule[]; options: BotRuleOptions }>()
    const [attempt, reload] = useState(0)
    const [error, fail] = useState('')
    const [message, report] = useState('')
    const [adding, add] = useState(false)
    const [draft, edit] = useState<Draft>()
    const [review, ask] = useState<Review>()
    const [busy, wait] = useState(false)
    const sending = useRef(false)
    const [removed, rememberRemoval] = useState<SpaceRule>()
    const dirty =
        !!draft &&
        (!draft.reviewed || JSON.stringify(draft.rule) !== JSON.stringify(spaceBody(draft.reviewed)))
    useEffect(() => (dirty || busy ? guardBrowserExit() : undefined), [dirty, busy])

    useEffect(() => {
        let current = true
        Promise.all([request<SpaceRule[]>('spaceRules'), request<BotRuleOptions>('spaceRuleOptions')])
            .then(([rules, options]) => {
                if (current) loaded({ rules, options })
            })
            .catch((e) => {
                if (current) fail(spaceRuleFailure(e, false))
            })
        return () => {
            current = false
        }
    }, [request, attempt])

    function refresh() {
        loaded(undefined)
        fail('')
        reload((n) => n + 1)
    }
    function list() {
        add(false)
        edit(undefined)
        ask(undefined)
        report('')
    }
    function back() {
        if (sending.current) return
        if (review) ask(undefined)
        else if (dirty) ask({ discard: true })
        else if (draft || adding) list()
        else close()
    }
    function update(change: Partial<BotRuleBody>) {
        if (draft) edit({ ...draft, rule: { ...draft.rule, ...change } })
    }
    async function confirm() {
        if (!review || sending.current) return
        if ('discard' in review) return list()
        sending.current = true
        wait(true)
        try {
            if ('remove' in review) {
                await request('removeSpaceRule', { reviewed: review.remove })
                rememberRemoval(review.remove)
            } else {
                await request(review.save.reviewed ? 'updateSpaceRule' : 'createSpaceRule', review.save)
                rememberRemoval(undefined)
            }
            list()
            report('remove' in review ? 'Rule removed.' : 'Rule saved.')
        } catch (e) {
            ask(undefined)
            report(spaceRuleFailure(e, true))
        } finally {
            sending.current = false
            wait(false)
            refresh()
        }
    }

    function begin(rule: BotRuleBody, reviewed?: SpaceRule) {
        report('')
        edit({ rule, reviewed })
    }
    function content() {
        if (error) return <Problem text={error} retry={refresh} />
        if (!data) return <T kind="sub">Loading rules…</T>
        if (draft) {
            const { rule, reviewed } = draft
            const latest = data.rules.find((row) => row.id === reviewed?.id)
            if (reviewed && JSON.stringify(latest) !== JSON.stringify(reviewed)) {
                return (
                    <>
                        <T kind="chatName">Latest version</T>
                        {latest ? <Summary item={latest} /> : <T>This rule was removed.</T>}
                        <T kind="chatName">Your draft</T>
                        <T select>{rule.name}</T>
                        <T select>{sentence(rule)}</T>
                        <T>{impact(rule, latest)}</T>
                        <T>Discard your draft to return to the latest rules.</T>
                        <Button title="Discard and reload" press={back} />
                    </>
                )
            }
            const problem = draftProblem(rule, data.options, 'space')
            return (
                <>
                    {!reviewed && !!message && data.rules.length > 0 && (
                        <>
                            <T kind="chatName">Latest rules</T>
                            {data.rules.map((item) => (
                                <Summary key={item.id} item={item} />
                            ))}
                        </>
                    )}
                    <T kind="chatName">{reviewed ? 'Edit rule' : 'New rule'}</T>
                    <RuleFields body={rule} settings={data.options} scope="space" update={update} />
                    <View style={s.row}>
                        <View style={s.fill}>
                            <T kind="name">Enabled</T>
                        </View>
                        <SettingSwitch
                            accessibilityLabel="Enabled"
                            value={rule.enabled}
                            onValueChange={(enabled) => update({ enabled })}
                        />
                    </View>
                    <View style={s.row}>
                        <View style={s.fill}>
                            <T kind="name">Locked</T>
                        </View>
                        <SettingSwitch
                            accessibilityLabel="Locked"
                            value={rule.locked}
                            onValueChange={(locked) => update({ locked })}
                        />
                    </View>
                    <T>{impact(rule, reviewed)}</T>
                    {problem ? (
                        <Problem text={problem} />
                    ) : (
                        <Button
                            primary
                            title="Review rule"
                            disabled={!dirty}
                            press={() => ask({ save: draft })}
                        />
                    )}
                </>
            )
        }
        const starters = <RuleStarters set={(body) => begin({ ...body, locked: false })} />
        if (adding) return starters
        return (
            <>
                {removed && <Button title="Recreate removed rule" press={() => begin(spaceBody(removed))} />}
                {!data.rules.length ? (
                    <>
                        <T>No rules apply across this space yet.</T>
                        {starters}
                    </>
                ) : (
                    <>
                        <T kind="sub">These checks run before each bot’s own rules, in the order shown.</T>
                        <View style={actions}>
                            <Button
                                primary
                                title="Add rule"
                                press={() => {
                                    report('')
                                    add(true)
                                }}
                            />
                            <Button
                                title="Reload rules"
                                icon="↻"
                                press={() => {
                                    report('')
                                    refresh()
                                }}
                            />
                        </View>
                        {data.rules.map((item) => (
                            <View key={item.id} style={[s.panel, { backgroundColor: c.panel }]}>
                                <Summary item={item} />
                                <View style={actions}>
                                    <Button
                                        title={'Edit ' + item.name}
                                        press={() => begin(spaceBody(item), item)}
                                    >
                                        <T kind="name">Edit</T>
                                    </Button>
                                    <Button title={'Remove ' + item.name} press={() => ask({ remove: item })}>
                                        <T kind="name" color={c.error}>
                                            Remove
                                        </T>
                                    </Button>
                                </View>
                            </View>
                        ))}
                    </>
                )}
            </>
        )
    }
    const editing = !!draft || adding
    const prompt = review && confirmation(review)
    return (
        <ScreenModal
            visible
            accessibilityLabel={prompt?.title ?? title}
            supportedOrientations={['portrait', 'landscape']}
            onRequestClose={back}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                {prompt ? (
                    <ConfirmationBody {...prompt} busy={busy} confirm={confirm} cancel={back} />
                ) : (
                    <>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button
                                title={editing ? 'Cancel edit' : 'Close rules'}
                                icon={editing ? '‹' : '×'}
                                press={back}
                            />
                            <View style={s.fill}>
                                <T kind="name">{title}</T>
                                <T kind="sub" one>
                                    {space}
                                </T>
                            </View>
                        </View>
                        <ScrollView
                            key={draft ? 'edit' : adding ? 'add' : 'list'}
                            contentContainerStyle={[s.page, c.settings?.page]}
                            automaticallyAdjustKeyboardInsets
                            keyboardShouldPersistTaps="handled"
                        >
                            {!!message && (
                                <View accessibilityLiveRegion="polite">
                                    <T>{message}</T>
                                </View>
                            )}
                            {content()}
                        </ScrollView>
                    </>
                )}
            </SafeAreaView>
        </ScreenModal>
    )
}

function Summary({ item }: { item: SpaceRule }) {
    return (
        <View style={s.group}>
            <T kind="name">{item.name}</T>
            <T>{sentence(item)}</T>
            <T kind="sub">
                {item.enabled ? 'On' : 'Off'}
                {item.locked ? ', locked' : ', unlocked'}
            </T>
            {item.offFor.length > 0 && <T kind="sub">Off for {botCount(item.offFor.length)}</T>}
            {item.notes.map((note, i) => (
                <T key={i} kind="sub">
                    {note}
                </T>
            ))}
        </View>
    )
}

function confirmation(review: Review) {
    if ('discard' in review)
        return {
            title: 'Discard this draft?',
            summary: 'Your edits haven’t been saved.',
            action: 'Discard draft',
            danger: true,
        }
    if ('remove' in review) {
        const item = review.remove
        return {
            title: 'Remove this rule for all bots?',
            summary: [
                item.name,
                sentence(item),
                'This removes the rule immediately.',
                item.offFor.length
                    ? 'Recreating it won’t restore exceptions for ' + botCount(item.offFor.length) + '.'
                    : '',
            ]
                .filter(Boolean)
                .join('\n\n'),
            action: 'Confirm removal',
            danger: true,
        }
    }
    const { rule, reviewed } = review.save
    return {
        title: reviewed ? 'Save changes for all bots?' : 'Create a rule for all bots?',
        summary: [rule.name, sentence(rule), impact(rule, reviewed)].join('\n\n'),
        action: reviewed ? 'Save rule' : 'Create rule',
    }
}
