import React, { useRef, useState } from 'react'
import { View } from 'react-native'
import { movesFocus } from './Feedback'
import { type Request, failure } from './client'
import type { BotRule } from './botRules'
import type { BotRoutine, RoutineOptions } from './botRoutines'
import type { Guard } from './useEditorExit'
import { actions, Confirmation, type Review } from './AutomationControls'
import { Button, T, s } from './ui'
import { useTheme } from './theme'
import { Choices, useOptions } from './EditorChoices'
import RuleEditor, { RuleTrial } from './RuleEditor'
import RoutineSecret, { CallAddress } from './RoutineSecret'
import {
    emptySecret,
    holdReveal,
    projectRow,
    replaceTitle,
    replaceWords,
    type SecretHold,
} from './routineDraft'
import RoutineCalls from './RoutineCalls'
import RoutineEditor from './RoutineEditor'
import { sentence } from './ruleDraft'
import { localTime, replies, scheduleWords } from './routineSchedule'

type Item = BotRoutine | BotRule

function detail(item: Item) {
    if ('trigger' in item)
        return item.trigger === 'call' ? 'Incoming call' : scheduleWords(item.cron, item.timeZone)
    if (item.allBots) return item.locked ? 'Space rule, locked' : 'Space rule'
    return item.inherited ? 'Inherited from ' + item.botName : 'This bot'
}

function on(item: Item) {
    return item.enabled && !('offHere' in item && item.offHere)
}

function summary(item: Item) {
    if ('trigger' in item) return [item.prompt, detail(item), replies[item.threadMode]].join('\n')
    return item.name + '\n' + sentence(item)
}

export default function BotAutomation({
    request,
    bot,
    name,
    paused,
    role,
    origin,
    section,
    initialRoutine,
    dirty,
    busy,
    lock,
    guard,
}: {
    request: Request
    bot: string
    name: string
    paused: boolean
    role: string
    origin: string
    section: 'rules' | 'routines'
    initialRoutine?: string
    dirty: boolean
    busy: boolean
    lock: (value: boolean) => void
    guard: Guard
}) {
    const c = useTheme()
    const rules = section === 'rules'
    const { data, refresh, notice, loading } = useOptions<Item[]>(request, section, { bot })
    const [selection, select] = useState(initialRoutine ?? '')
    const [editing, edit] = useState<Item | 'new'>()
    const [reviewed, review] = useState<Review>()
    const [error, fail] = useState('')
    const [message, report] = useState('')
    const [trial, show] = useState(false)
    const [expanded, expand] = useState(false)
    const item = data?.find((entry) => entry.id === selection)
    const routine = item && 'trigger' in item ? item : undefined
    const rule = item && 'conditions' in item ? item : undefined
    const mine = useOptions<BotRoutine[]>(request, 'myRoutines', routine ? {} : null)
    const owner = routine && mine.data?.find((row) => row.id === routine.id && row.botId === bot)
    const actor = { role, userId: owner?.ownerUserId ?? '' }
    const call = routine?.trigger === 'call'
    const settings = useOptions<RoutineOptions>(
        request,
        'routineOptions',
        call || (!rules && editing === 'new') ? { bot } : null,
    )
    const row = routine && projectRow(routine, actor, settings.data, origin)
    const [secret, display] = useState<{ hold: SecretHold; signed: boolean }>()
    function reveal(saved: BotRoutine) {
        const hold = holdReveal(emptySecret(), saved, origin)
        if (!hold.revealed) return 'The secret was unavailable. Replace it to get a new one.'
        display({ hold, signed: !!saved.callAuth })
        return saved.enabled ? 'Secret replaced.' : 'This routine is off until you turn it on.'
    }
    function replace(current: BotRoutine) {
        review({
            title: replaceTitle,
            summary: [name, current.prompt, replaceWords].join('\n\n'),
            action: 'Confirm replacement',
            danger: true,
            save: async () =>
                reveal(
                    await request<BotRoutine>('replaceRoutineSecret', {
                        bot,
                        routine: current.id,
                    }),
                ),
        })
    }
    const longPrompt = routine && (routine.prompt.length > 20 || routine.prompt.includes('\n'))
    const ownRule = rule && !rule.inherited && !rule.allBots && !rule.locked
    const editable = ownRule || (owner && (!call || settings.data?.allowCalls))
    const canToggle = editable || routine?.enabled || (rule?.allBots && rule.enabled && !rule.locked)
    const top = useRef<React.ComponentRef<typeof View>>(null)
    const sending = useRef(false)
    const focusEditor = useRef(false)
    React.useLayoutEffect(() => {
        if (focusEditor.current) top.current?.focus()
        focusEditor.current = false
    }, [editing])
    function open(target?: Item | 'new') {
        report('')
        expand(false)
        show(false)
        focusEditor.current = movesFocus && target !== editing
        edit(target)
    }
    function cancel() {
        review(undefined)
        fail('')
    }
    async function confirm() {
        if (!reviewed || busy || dirty || sending.current) return
        sending.current = true
        lock(true)
        fail('')
        try {
            const result = await reviewed.save()
            cancel()
            open()
            report(result)
            refresh()
            if (routine) mine.refresh()
        } catch (e) {
            fail(failure(e))
        } finally {
            sending.current = false
            lock(false)
        }
    }
    function toggle(current: Item) {
        const enabled = !on(current)
        const verb = enabled ? 'Turn on' : 'Turn off'
        review({
            title: verb + ' for ' + name + '?',
            summary: summary(current) + '\n\nThis takes effect immediately for this bot.',
            action: 'Confirm ' + verb.toLowerCase(),
            save: async () => {
                const args = { bot, reviewed: current }
                if ('trigger' in current)
                    await request(enabled ? 'updateRoutine' : 'disableRoutine', {
                        ...args,
                        routine: current.id,
                        enabled,
                    })
                else if (current.allBots)
                    await request('setSpaceRuleForBot', { ...args, rule: current.id, on: enabled })
                else await request('enableRule', { ...args, rule: current.id, enabled })
                return enabled ? 'Turned on.' : 'Turned off.'
            },
        })
    }
    function reviewAction(current: Item, run = false) {
        const noun = rules ? 'rule' : 'routine'
        review({
            title: run ? 'Run once as you?' : 'Remove this ' + noun + ' from ' + name + '?',
            summary:
                summary(current) +
                '\n\n' +
                (run
                    ? 'This sends the prompt now under your account. The schedule stays the same.'
                    : 'This removes it immediately. You can’t undo this here.'),
            action: run ? 'Run now' : 'Confirm removal',
            danger: !run,
            save: async () => {
                const latest = await request<Item[]>(section, { bot })
                if (JSON.stringify(latest.find((row) => row.id === current.id)) !== JSON.stringify(current))
                    throw new Error('This ' + noun + ' changed. Cancel and reload before trying again.')
                if (run) {
                    await request('runRoutine', { bot, routine: current.id })
                    return 'Prompt sent. The schedule hasn’t changed.'
                }
                if ('trigger' in current) await request('removeRoutine', { bot, routine: current.id })
                else await request('removeRule', { bot, rule: current.id })
                select('')
                return rules ? 'Rule removed.' : 'Routine removed.'
            },
        })
    }
    if (secret)
        return (
            <RoutineSecret
                initial={secret.hold}
                signed={secret.signed}
                guard={guard}
                clear={() => display(undefined)}
            />
        )
    const props = { request, bot, name, guard, busy, review, select, cancel: () => open() }
    const subject = editing === 'new' ? undefined : editing
    return (
        <>
            <View ref={top} {...(movesFocus ? { tabIndex: -1 as const } : {})} style={s.group}>
                {editing ? (
                    rules ? (
                        <RuleEditor
                            {...props}
                            item={subject && 'conditions' in subject ? subject : undefined}
                        />
                    ) : (
                        <RoutineEditor
                            {...props}
                            {...{ actor, settings, reveal }}
                            item={subject && 'trigger' in subject ? subject : undefined}
                        />
                    )
                ) : !data ? (
                    loading ? (
                        <T kind="sub">Loading {section}…</T>
                    ) : (
                        notice
                    )
                ) : (
                    <>
                        {initialRoutine && selection === initialRoutine && !routine && (
                            <T>That routine is no longer listed. Reload to check for changes.</T>
                        )}
                        {!rules && paused && <T>Routines won’t run while {name} is paused.</T>}
                        {dirty ? (
                            <T>Save or discard the bot draft before changing {section}.</T>
                        ) : (
                            <View style={actions}>
                                <Button
                                    primary
                                    title={rules ? 'Add rule' : 'Add routine'}
                                    press={() => open('new')}
                                />
                                {!!selection && (
                                    <Button
                                        icon="↻"
                                        title={'Reload ' + section}
                                        press={() => {
                                            report('')
                                            refresh()
                                            if (routine) mine.refresh()
                                        }}
                                    />
                                )}
                            </View>
                        )}
                        {!!message && (
                            <View accessibilityLiveRegion="polite">
                                <T>{message}</T>
                            </View>
                        )}
                        {!data.length ? (
                            <T>
                                {rules
                                    ? 'Choose what ' + name + ' should check in chats and routines.'
                                    : 'Give ' + name + ' a task and choose when it repeats.'}
                            </T>
                        ) : (
                            <Choices
                                title={rules ? 'Checks' : 'Scheduled and incoming work'}
                                items={data.map((entry) => ({
                                    value: entry.id,
                                    label: 'trigger' in entry ? entry.prompt : entry.name,
                                    detail: (on(entry) ? 'On' : 'Off') + ' — ' + detail(entry),
                                }))}
                                value={selection}
                                disabled={busy}
                                choose={(id) => {
                                    select(id)
                                    show(false)
                                    expand(false)
                                    report('')
                                }}
                            />
                        )}
                        {rule && (
                            <>
                                <T select>{sentence(rule)}</T>
                                {rule.locked ? (
                                    <T kind="sub">Locked in this space. This bot can’t opt out.</T>
                                ) : rule.allBots ? (
                                    <T kind="sub">
                                        {rule.enabled
                                            ? 'Only this bot’s opt-out can change here.'
                                            : 'Off for all bots.'}
                                    </T>
                                ) : (
                                    rule.inherited && (
                                        <T kind="sub">Only {rule.botName}’s editor can change this rule.</T>
                                    )
                                )}
                                {!!rule.notes.length && (
                                    <View accessibilityLiveRegion="polite">
                                        <T kind="sub">{rule.notes.join('\n')}</T>
                                    </View>
                                )}
                                <Button
                                    title={trial ? 'Close sample' : 'Try saved rules'}
                                    press={() => show(!trial)}
                                />
                                {trial && (
                                    <RuleTrial request={request} bot={bot} checkpoint={rule.checkpoint} />
                                )}
                            </>
                        )}
                        {routine && (
                            <>
                                <T>
                                    {detail(routine)}. {replies[routine.threadMode]}.
                                </T>
                                {longPrompt && (
                                    <>
                                        <Button
                                            title={expanded ? 'Hide full prompt' : 'Show full prompt'}
                                            press={() => expand(!expanded)}
                                        />
                                        {expanded && <T select>{routine.prompt}</T>}
                                    </>
                                )}
                                {!!routine.nextRunAt && (
                                    <T kind="sub">
                                        Next run — {localTime(routine.nextRunAt, routine.timeZone)}
                                    </T>
                                )}
                                {!!routine.lastOutcome && (
                                    <T kind="sub">Last result — {routine.lastOutcome.replaceAll('_', ' ')}</T>
                                )}
                                {mine.notice}
                                {settings.notice}
                                {call && row?.gate.canChange && (
                                    <RoutineCalls
                                        key={routine.id}
                                        routine={routine}
                                        request={request}
                                        review={review}
                                        creator={row.gate.canRewrite}
                                        disabled={busy || dirty || !settings.data?.allowCalls}
                                    />
                                )}
                                {!!row?.address && <CallAddress key={row.address} address={row.address} />}
                                {mine.data && !owner && (
                                    <T kind="sub">
                                        Only the person who made this routine can edit it or turn it on.
                                    </T>
                                )}
                                {call && settings.data && !settings.data.allowCalls && (
                                    <T>Incoming calls are off on this server.</T>
                                )}
                            </>
                        )}
                        {item && !dirty && (
                            <View style={actions}>
                                {editable && (
                                    <Button
                                        title={rules ? 'Edit rule' : 'Edit routine'}
                                        press={() => open(item)}
                                    />
                                )}
                                {canToggle && (
                                    <Button
                                        title={(on(item) ? 'Turn off' : 'Turn on') + ' for this bot'}
                                        press={() => toggle(item)}
                                    />
                                )}
                                {routine && row?.gate.canReplaceSecret && (
                                    <Button title="Replace secret" press={() => replace(routine)} />
                                )}
                                {routine && !paused && (
                                    <Button title="Run once" press={() => reviewAction(routine, true)} />
                                )}
                                {(routine || ownRule) && (
                                    <Button
                                        title={rules ? 'Remove rule' : 'Remove routine'}
                                        press={() => reviewAction(item)}
                                    >
                                        <T color={c.error} kind="name">
                                            {rules ? 'Remove rule' : 'Remove routine'}
                                        </T>
                                    </Button>
                                )}
                            </View>
                        )}
                    </>
                )}
            </View>
            {reviewed && (
                <Confirmation {...reviewed} confirm={confirm} cancel={cancel} busy={busy} error={error} />
            )}
        </>
    )
}
