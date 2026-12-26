import { LeadActivityPanel } from './LeadActivityPanel'
import { ScreenModal } from './ScreenNavigation'
import React, { useEffect, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { actions, ConfirmationBody } from './AutomationControls'
import { botPlanLists, initiativeBodyOf, type BotInitiative, type BotPlanEntry } from './botInitiative'
import { guardBrowserExit } from './bridge'
import { failure, type Bot, type Request } from './client'
import { ApiError } from './http'
import { EntryFields, levels, SettingsFields } from './InitiativeFields'
import {
    entryBody,
    entryDraft,
    lists,
    settingsBody,
    settingsDraft,
    type EntryDraft,
    type SettingsDraft,
} from './initiativeDraft'
import { spendWords } from './initiativeSpend'
import { deviceZone, localTime } from './routineSchedule'
import { useTheme } from './theme'
import { Button, Icon, Problem, T, Toggle, s } from './ui'

type Props = { bot: Bot; request: Request; openSource?: (place: { threadId: string; messageId: string }) => void }
type Draft = { settings: SettingsDraft } | { entry: EntryDraft; original?: BotPlanEntry }
type Prompt = { title: string; summary: string; action: string; confirm: () => void }

export default function Initiative({
    label,
    ...props
}: Props & { launch?: () => void; label?: string }) {
    const c = useTheme()
    const [open, show] = useState(false)
    return (
        <>
            <Button title={(label ?? 'Initiative') + ' for ' + props.bot.name} press={props.launch ?? (() => show(true))}>
                {label ? <T>{label}</T> : <T color={c.sub}>Initiative</T>}
            </Button>
            {open && <InitiativePanel key={props.bot.id} {...props} close={() => show(false)} />}
        </>
    )
}

export function InitiativePanel({ bot, request, openSource, close }: Props & { close: () => void }) {
    const c = useTheme()
    const [zone] = useState(deviceZone)
    const [saved, set] = useState<BotInitiative>()
    const [attempt, retry] = useState(0)
    const [activity, showActivity] = useState<'open' | 'activity'>()
    const [plan, showPlan] = useState(false)
    const [draft, edit] = useState<Draft>()
    const [prompt, ask] = useState<Prompt>()
    const [error, fail] = useState('')
    const [message, report] = useState('')
    const [stale, block] = useState(false)
    const [busy, wait] = useState(false)
    const sending = useRef(false)
    const dirty =
        saved &&
        draft &&
        ('settings' in draft
            ? JSON.stringify(draft.settings) !== JSON.stringify(settingsDraft(saved))
            : JSON.stringify(draft.entry) !== JSON.stringify(entryDraft(draft.original)))
    useEffect(() => (dirty || busy ? guardBrowserExit() : undefined), [dirty, busy])
    useEffect(() => {
        let active = true
        request<BotInitiative>('botInitiative', { timeZone: zone }).then(
            data => {
                if (active) set(data)
            },
            e => {
                if (active) fail(failure(e))
            },
        )
        return () => {
            active = false
        }
    }, [request, attempt, zone])

    function change(next?: Draft) {
        edit(next)
        ask(undefined)
        report('')
        fail('')
    }
    function reload() {
        change()
        block(false)
        set(undefined)
        retry(n => n + 1)
    }
    async function reloadPlan() {
        if (sending.current || !saved) return
        sending.current = true
        wait(true)
        change()
        try {
            const entries = await request<BotPlanEntry[]>('botPlan', {})
            set({ ...saved, plan: entries })
            block(false)
        } catch (e) {
            fail(failure(e))
            block(true)
        } finally {
            sending.current = false
            wait(false)
        }
    }
    function back() {
        if (sending.current) return
        if (prompt) return ask(undefined)
        if (dirty)
            return ask({
                title: 'Discard this draft?',
                summary: stale
                    ? 'Reload the latest version and discard your local edits.'
                    : 'Your edits haven’t been saved.',
                action: 'Discard draft',
                confirm: () => (stale ? reload() : change()),
            })
        if (stale && draft) reload()
        else if (draft) change()
        else if (plan) {
            change()
            showPlan(false)
            if (stale || !saved) reload()
        } else close()
    }

    async function write(action: string, args: Record<string, unknown>, success: string) {
        if (sending.current || stale || !saved) return
        sending.current = true
        wait(true)
        fail('')
        report('')
        try {
            const input = { timeZone: zone, ...args }
            if (plan) {
                const item = await request<BotPlanEntry | undefined>(action, input)
                const entries = saved.plan.filter(row => row.id !== args.entryId)
                set({ ...saved, plan: item ? [...entries, item] : entries })
            } else {
                set(await request<BotInitiative>(action, input))
            }
            change()
            report(success)
        } catch (e) {
            ask(undefined)
            fail(failure(e))
            block(!(e instanceof ApiError && e.status === 400))
        } finally {
            sending.current = false
            wait(false)
        }
    }
    function save() {
        if (!saved || !draft) return
        try {
            if ('entry' in draft) {
                const { original, entry } = draft
                const args = entryBody(entry, original)
                return original
                    ? write(
                          'changeBotPlanEntry',
                          { ...args, entryId: original.id, reviewed: original },
                          'Entry saved.',
                      )
                    : write('addBotPlanEntry', args, 'Entry added.')
            }
            const changes = settingsBody(draft.settings)
            const reviewed = initiativeBodyOf(saved, {})
            const removed = saved.changeFeeds.filter(
                feed => feed.selected && !changes.changeFeeds.includes(feed.toolId),
            )
            const confirm = () =>
                write('setBotInitiative', { changes, reviewed, confirmed: !!removed.length }, 'Settings saved.')
            if (!removed.length) return confirm()
            ask({
                title: 'Remove change feeds?',
                summary:
                    'You can’t add these feeds back here. Saving removes them from your settings.\n\n' +
                    removed.map(feed => feed.name || feed.connection || feed.toolId).join('\n'),
                action: 'Remove and save',
                confirm,
            })
        } catch (e) {
            fail(failure(e))
        }
    }
    function remove(item: BotPlanEntry) {
        ask({
            title: 'Remove this entry?',
            summary: 'This can’t be undone.\n\n' + lists[item.list] + '\n' + item.text,
            action: 'Confirm removal',
            confirm: () =>
                write(
                    'removeBotPlanEntry',
                    {
                        entryId: item.id,
                        reviewed: item,
                        confirmed: true,
                    },
                    'Entry removed.',
                ),
        })
    }

    const title = draft
        ? 'settings' in draft
            ? 'Your settings'
            : draft.original
              ? 'Edit entry'
              : 'Add entry'
        : plan
          ? 'Game plan'
          : 'Initiative'
    function content(data: BotInitiative) {
        if (draft)
            return 'settings' in draft ? (
                <SettingsFields
                    saved={data}
                    request={request}
                    draft={draft.settings}
                    update={patch => {
                        edit({ settings: { ...draft.settings, ...patch } })
                        if (!stale) fail('')
                    }}
                />
            ) : (
                <EntryFields
                    draft={draft.entry}
                    update={patch => {
                        edit({ ...draft, entry: { ...draft.entry, ...patch } })
                        if (!stale) fail('')
                    }}
                />
            )
        if (plan)
            return (
                <>
                    {!data.plan.length && (
                        <T>Add goals, deadlines or ideas you want your bots to track.</T>
                    )}
                    <Button
                        primary
                        title="Add entry"
                        disabled={stale}
                        press={() => change({ entry: entryDraft() })}
                    />
                    {botPlanLists.map(list => {
                        const rows = data.plan.filter(item => item.list === list)
                        return rows.length ? (
                            <View key={list} style={s.group}>
                                <T kind="chatName">{lists[list]}</T>
                                {rows.map(item => (
                                    <View key={item.id} style={[s.panel, { backgroundColor: c.panel }]}>
                                        <T select>{item.text}</T>
                                        {!!item.due && <T kind="sub">Due {localTime(item.due, zone)}</T>}
                                        <View style={actions}>
                                            <Button
                                                title={'Edit ' + item.text}
                                                disabled={stale}
                                                press={() =>
                                                    change({ original: item, entry: entryDraft(item) })
                                                }
                                            >
                                                <T kind="name">Edit</T>
                                            </Button>
                                            <Button
                                                title={'Remove ' + item.text}
                                                disabled={stale}
                                                press={() => remove(item)}
                                            >
                                                <T kind="name" color={c.error}>
                                                    Remove
                                                </T>
                                            </Button>
                                        </View>
                                    </View>
                                ))}
                            </View>
                        ) : null
                    })}
                </>
            )
        const { quietHours: hours, pausedUntil } = data
        const day = spendWords(data, moment => localTime(moment, hours.timeZone))
        const paused = pausedUntil && Date.parse(pausedUntil) > Date.now()
        const leads = data.lead?.botId.toLowerCase() === bot.id.toLowerCase()
        const reason = !data.deploymentAllowed
            ? 'Initiative is off on this server.'
            : data.lead && !data.botAllowed
              ? data.lead.name + ' has initiative turned off.'
              : leads && bot.status === 'paused'
                ? 'This bot is paused. If you have another bot, it becomes your lead.'
                : ''
        return (
            <>
                <T kind="sub">These settings are just for you. You keep them if you switch leads.</T>
                {!!reason && <T>{reason}</T>}
                <View style={[s.panel, { backgroundColor: c.panel }]}>
                    <T kind="sub">Lead bot</T>
                    <T kind="chatName">{data.lead?.name ?? 'None yet'}</T>
                    <T>
                        {data.lead
                            ? 'Your lead checks your plan and messages you when something needs attention.'
                            : 'The next bot you message becomes your lead.'}
                    </T>
                    {!leads && bot.status === 'active' && data.deploymentAllowed && (
                        <Button
                            title={'Make ' + bot.name + ' my lead'}
                            style={{ backgroundColor: c.over }}
                            disabled={stale}
                            press={() =>
                                write(
                                    'setInitiativeLead',
                                    { bot: bot.id },
                                    bot.name + ' is now your lead.',
                                )
                            }
                        />
                    )}
                </View>
                <View style={[s.panel, { backgroundColor: c.panel }]}>
                    <View style={s.row}>
                        <View style={s.fill}>
                            <T kind="sub">Your level</T>
                            <T kind="chatName">{levels[data.level]}</T>
                        </View>
                        {(paused || (!reason && data.level !== 'off')) && (
                            <Button
                                title={paused ? 'Resume' : 'Pause for today'}
                                disabled={stale}
                                press={() =>
                                    write(
                                        'pauseBotInitiative',
                                        { paused: !paused },
                                        paused ? 'Pause cleared.' : '',
                                    )
                                }
                            />
                        )}
                    </View>
                    {paused && <T>Paused until {localTime(pausedUntil, hours.timeZone)}</T>}
                    <T>
                        Quiet from {hours.start} to {hours.end} in {hours.timeZone}
                    </T>
                    {data.kinds.morningBrief && <T>Weekday brief at {data.briefTime}</T>}
                    <T>{day.limit}</T>
                    <T>{day.used}</T>
                    {!!day.note && <T kind="sub">{day.note}</T>}
                    <Button
                        primary
                        title="Edit settings"
                        disabled={stale}
                        press={() => change({ settings: settingsDraft(data) })}
                    />
                </View>
                {!!data.watched.length && (
                    <View style={[s.panel, { backgroundColor: c.panel }]}>
                        <T kind="chatName">Checked for changes</T>
                        <T kind="sub">Your lead only keeps the titles and times.</T>
                        {data.watched.map(({ kind, on }) => (
                            <Toggle
                                key={kind}
                                label={'Check my ' + kind}
                                value={on}
                                disabled={stale}
                                change={next =>
                                    write(
                                        'watchSource',
                                        { kind, on: next },
                                        next
                                            ? 'Your ' + kind + ' is checked again.'
                                            : 'Your ' + kind + ' isn’t checked anymore.',
                                    )
                                }
                            />
                        ))}
                    </View>
                )}
                {(['open', 'activity'] as const).map(view => {
                    const label = view === 'open' ? 'What your lead is keeping track of' : 'On its own'
                    return (
                        <Button key={view} title={label} style={[s.item, { backgroundColor: c.panel }]}
                            press={() => showActivity(view)}>
                            <View style={s.fill}><T kind="name">{label}</T></View>
                            <Icon name="Next" color={c.sub} />
                        </Button>
                    )
                })}
                <Button
                    title="See the game plan"
                    style={[s.item, { backgroundColor: c.panel }]}
                    disabled={stale}
                    press={() => {
                        change()
                        showPlan(true)
                    }}
                >
                    <View style={s.fill}>
                        <T kind="name">See the game plan</T>
                        <T kind="sub">
                            {data.plan.length === 1
                                ? '1 entry'
                                : data.plan.length
                                  ? data.plan.length + ' entries'
                                  : 'Add your first entry'}
                        </T>
                    </View>
                    <Icon name="Next" color={c.sub} />
                </Button>
            </>
        )
    }
    if (activity) return (
        <LeadActivityPanel request={request} view={activity} openSource={openSource}
            close={() => { showActivity(undefined); reload() }} />
    )
    return (
        <ScreenModal
            visible
            accessibilityLabel={prompt?.title ?? title}
            onRequestClose={back}
            supportedOrientations={['portrait', 'landscape']}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                {prompt ? (
                    <ConfirmationBody {...prompt} danger busy={busy} cancel={back} />
                ) : busy ? (
                    <View style={[s.fill, s.center]} accessibilityLiveRegion="polite">
                        <T>Waiting for the server…</T>
                    </View>
                ) : (
                    <>
                        <View
                            style={[
                                s.bar,
                                {
                                    borderColor: c.line,
                                    width: '100%',
                                    maxWidth: s.page.maxWidth,
                                    alignSelf: 'center',
                                },
                            ]}
                        >
                            {!(draft && stale) && (
                                <Button
                                    title={
                                        draft ? 'Cancel edit' : plan ? 'Back to initiative' : 'Close initiative'
                                    }
                                    icon={draft || plan ? '‹' : '×'}
                                    press={back}
                                />
                            )}
                            <View style={s.fill}>
                                <T kind="name">{title}</T>
                            </View>
                            {draft ? (
                                stale ? (
                                    <Button title="Discard and reload" press={back} />
                                ) : (
                                    <Button
                                        primary
                                        title={'settings' in draft ? 'Save settings' : 'Save entry'}
                                        disabled={!dirty}
                                        press={save}
                                    />
                                )
                            ) : (
                                saved && (
                                    <Button
                                        title={'Reload ' + title.toLowerCase()}
                                        icon="↻"
                                        press={plan ? reloadPlan : reload}
                                    />
                                )
                            )}
                        </View>
                        {!!error && <Problem text={error} retry={saved ? undefined : reload} />}
                        <ScrollView
                            key={title}
                            contentContainerStyle={s.page}
                            automaticallyAdjustKeyboardInsets
                            keyboardShouldPersistTaps="handled"
                        >
                            {!!message && (
                                <View accessibilityLiveRegion="polite">
                                    <T>{message}</T>
                                </View>
                            )}
                            {saved ? content(saved) : !error && <T>Loading initiative…</T>}
                        </ScrollView>
                    </>
                )}
            </SafeAreaView>
        </ScreenModal>
    )
}
