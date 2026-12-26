import React, { useEffect, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { actions } from './AutomationControls'
import { EntryFields } from './InitiativeFields'
import { ScreenModal } from './ScreenNavigation'
import { initiativeBodyOf, type BotInitiative, type BotPlanEntry } from './botInitiative'
import { failure, type Message, type Request } from './client'
import { entryBody, entryDraft, type EntryDraft } from './initiativeDraft'
import { propose, suggestion, type ActivityView, type LeadActivity, type Line, type TrackedItem } from './leadActivity'
import { deviceZone, localTime } from './routineSchedule'
import { useTheme } from './theme'
import { Button, Problem, T, Toggle, s } from './ui'

type Place = { threadId: string; messageId: string }
type Props = { request: Request; openSource?: (place: Place) => void }
type Edit = { original: BotPlanEntry; draft: EntryDraft }
const names: Record<string, string> = {
    pass: 'Plan check', lookup: 'Lookup', dream: 'Overnight review', review: 'Skill review',
    morning_brief: 'Morning brief', draft_ready: 'Draft', quiet: 'Stayed quiet', check: 'Follow-up',
    open_loop: 'Reminder', heads_up: 'Heads-up', idea: 'Idea', prep: 'Preparation',
}
const when = (value: string) => localTime(value, deviceZone())

export function LeadActivityPanel({ request, view, message, close, openSource }: Props & {
    view: ActivityView; message?: string; close: () => void
}) {
    const c = useTheme()
    const [quiet, chooseQuiet] = useState(false)
    const [data, set] = useState<LeadActivity>()
    const [error, fail] = useState('')
    const [attempt, reload] = useState(0)
    const [limit, more] = useState(20)
    const [busy, wait] = useState(false)
    const [edit, change] = useState<Edit>()
    const [dismiss, confirm] = useState<TrackedItem>()
    const [notice, report] = useState('')
    const sending = useRef(false)
    const title = edit ? 'Edit item' : message ? 'Why this?' : view === 'open' ? 'What your lead is keeping track of' : 'On its own'
    const selected = quiet ? 'quiet' : view
    const retry = () => reload(n => n + 1)
    useEffect(() => {
        let live = true
        set(undefined)
        fail('')
        request<LeadActivity>('leadActivity', { view: selected, message }).then(
            result => { if (live) set(result) },
            e => { if (live) fail(failure(e)) },
        )
        return () => { live = false }
    }, [request, selected, message, attempt])

    function back() {
        if (sending.current) return
        if (edit) { change(undefined); fail('') }
        else if (dismiss) confirm(undefined)
        else close()
    }
    async function perform(action: () => Promise<unknown>, success?: string) {
        if (sending.current) return
        sending.current = true
        wait(true)
        fail('')
        report('')
        try {
            await action()
            if (success) {
                change(undefined)
                confirm(undefined)
                report(success)
                retry()
            }
        } catch (e) {
            fail(failure(e))
        } finally {
            sending.current = false
            wait(false)
        }
    }
    async function current(item: TrackedItem) {
        const entry = (await request<BotPlanEntry[]>('botPlan')).find(e => e.id === item.id)
        const due = (value: string | null) => value === null ? null : Date.parse(value)
        if (!entry || entry.text !== item.title || due(entry.due) !== due(item.due)) {
            throw new Error('This item changed. Reload to see it.')
        }
        return entry
    }
    function tracked(item: TrackedItem) {
        const open = item.state === 'open' || item.state === 'waiting'
        return <View key={item.id} style={s.group}>
            <T kind="name">{item.title}</T>
            {item.noticedBy && <T kind="sub">Noticed by {item.noticedBy}</T>}
            {item.due && <T>Due {when(item.due)}</T>}
            {open && item.nextCheckAt && <T>Next check {when(item.nextCheckAt)}</T>}
            {!open && <T kind="sub">{item.state === 'dismissed' ? 'Dismissed' : 'Done'}</T>}
            {item.sources.map(({ label, threadId, messageId }, index) =>
                threadId && messageId && openSource
                    ? <Button key={index} title={'Open source for ' + item.title} disabled={busy}
                        press={() => openSource({ threadId, messageId })}>
                        <T color={c.intent}>Open source message</T>
                    </Button>
                    : <T key={index} kind="sub">{label}</T>
            )}
            {open && (dismiss?.id === item.id ? <>
                <T>Dismiss this item? It won’t come up again unless something changes.</T>
                <View style={actions}>
                    <Button title="Keep item" disabled={busy} press={() => confirm(undefined)} />
                    <Button title="Confirm dismissal" disabled={busy} press={() => perform(async () =>
                        request('removeBotPlanEntry', { entryId: item.id, confirmed: true, reviewed: await current(item) }),
                        'Item dismissed.')} />
                </View>
            </> : <View style={actions}>
                <Button title={'Mark done: ' + item.title} disabled={busy} press={() => perform(async () =>
                    request('finishPlanEntry', { entryId: item.id, confirmed: true, reviewed: await current(item) }),
                    'Marked done.')}><T color={c.intent}>Done</T></Button>
                <Button title={'Edit: ' + item.title} disabled={busy} press={() => perform(async () => {
                    const original = await current(item)
                    change({ original, draft: entryDraft(original) })
                })}><T>Edit</T></Button>
                <Button title={'Dismiss: ' + item.title} disabled={busy} press={() => confirm(item)}><T>Dismiss</T></Button>
            </View>)}
        </View>
    }
    function line(row: Line) {
        const { threadId, messageId } = row
        return <View key={row.id} style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">{names[row.kind] ?? 'Message'}{row.bot ? ' from ' + row.bot : ''}</T>
            <T kind="sub">{when(row.at)}</T>
            <T>{row.reason}</T>
            {row.costs.map(cost => <T key={cost.currency} kind="sub">
                {cost.currency} {cost.amount}{cost.unpriced ? ' plus unpriced calls' : ''}
            </T>)}
            {row.items.map(tracked)}
            {!message && threadId && messageId && openSource &&
                <Button title="Go to message" disabled={busy} press={() => openSource({ threadId, messageId })} />}
            {row.dreamId && <Button title="Undo overnight changes" disabled={busy} press={() =>
                perform(() => request('undoDream', { dream: row.dreamId }), 'Overnight changes undone.')} />}
        </View>
    }
    const count = data ? data.items.length + data.activity.length : 0
    return <ScreenModal visible accessibilityLabel={title} onRequestClose={back}>
        <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button title={edit ? 'Cancel edit' : 'Back'} icon="‹" disabled={busy} press={back} />
                <View style={s.fill}><T kind="name">{title}</T></View>
                {!edit && <Button title="Reload activity" icon="↻" disabled={busy} press={retry} />}
            </View>
            {!!error && <Problem text={error} retry={edit ? undefined : retry} />}
            <ScrollView key={edit ? 'edit' : selected} contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
                {edit ? <>
                    <EntryFields draft={edit.draft} update={part => change({ ...edit, draft: { ...edit.draft, ...part } })} />
                    <Button primary title="Save item" disabled={busy} press={() => perform(() =>
                        request('changeBotPlanEntry', { entryId: edit.original.id, reviewed: edit.original, ...entryBody(edit.draft, edit.original) }),
                        'Item saved.')} />
                </> : <>
                    {!message && view === 'activity' && <Toggle label="Quiet decisions only" value={quiet} disabled={busy}
                        change={value => { chooseQuiet(value); more(20); confirm(undefined); report('') }} />}
                    {!!notice && <View accessibilityLiveRegion="polite"><T>{notice}</T></View>}
                    {!data && !error && <T>Loading…</T>}
                    {data && !count && <T>{message ? 'This message is no longer available.' : quiet ? 'No quiet decisions yet.'
                        : view === 'open' ? 'Nothing to follow up on.' : 'No activity yet.'}</T>}
                    {data?.items.slice(0, limit).map(item =>
                        <View key={item.id} style={[s.panel, { backgroundColor: c.panel }]}>{tracked(item)}</View>
                    )}
                    {data?.activity.slice(0, limit).map(line)}
                    {count > limit && <Button title="Show more" press={() => more(n => n + 20)} />}
                </>}
            </ScrollView>
        </SafeAreaView>
    </ScreenModal>
}

export function WhyThis({ request, message, openSource }: Props & { message: string }) {
    const [open, show] = useState(false)
    return <>
        <Button title="Why this?" press={() => show(true)} />
        {open && <LeadActivityPanel request={request} message={message} view="activity" close={() => show(false)}
            openSource={place => { show(false); openSource?.(place) }} />}
    </>
}

export function SteeringCard({ message, messages, request, thread }: {
    message: Message; messages: Message[]; request: Request; thread: string
}) {
    const c = useTheme()
    const [busy, wait] = useState(false)
    const [result, report] = useState('')
    const [error, fail] = useState('')
    const [hidden, hide] = useState(false)
    const sending = useRef(false)
    const intent = suggestion(message, false)
    if (!intent || hidden || [...messages].reverse().find(m => m.owned && m.role === 'user')?.id !== message.id) return null
    const previous = intent.kind === 'less'
        ? messages.slice(0, messages.findIndex(m => m.id === message.id)).reverse().find(m => m.outreach)
        : undefined
    if (intent.kind === 'less' && !previous) return null
    const words = intent.kind === 'less' ? 'Give “Less of this” feedback on the message below?'
        : intent.kind === 'morning' ? 'Send just the morning brief and skip other reminders?'
        : 'Stop reminders about “' + intent.topic + '”?'
    async function apply() {
        if (!intent || sending.current) return
        sending.current = true
        wait(true)
        fail('')
        try {
            if (intent.kind === 'less' && previous) {
                await request('giveOutreachFeedback', { thread, message: previous.id, feedback: 'less_of_this' })
                report('Feedback saved.')
            } else if (intent.kind !== 'less') {
                const timeZone = deviceZone()
                const current = await request<BotInitiative>('botInitiative', { timeZone })
                const changes = propose(intent, current)
                if (changes) await request('setBotInitiative', { timeZone, reviewed: initiativeBodyOf(current, {}), changes })
                report(changes ? 'Settings saved.' : 'Already set.')
            }
        } catch (e) {
            fail(failure(e))
        } finally {
            sending.current = false
            wait(false)
        }
    }
    return <View style={[s.panel, { backgroundColor: c.panel }]} accessibilityLiveRegion="polite">
        <T>{result || words}</T>
        {!result && previous && <T kind="sub">“{previous.text}”</T>}
        {!!error && <Problem text={error} />}
        {!result && <View style={actions}>
            <Button primary title={intent.kind === 'less' ? 'Save feedback' : 'Apply change'} disabled={busy} press={apply} />
            <Button title="No thanks" disabled={busy} press={() => hide(true)} />
        </View>}
    </View>
}
