import React, { useEffect, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { failure, type Request } from './client'
import { Pending } from './Feedback'
import {
    changedSince, comparedPages, historyRows,
    type ChangedPage, type HistoryRow, type PageChange, type PageChangeDetail, type PageHistory, type PageVersion,
} from './knowledge'
import { Outcome, Sheet, useOutcome } from './KnowledgePieces'
import { TextLink } from './LookupCard'
import { layout, useTheme } from './theme'
import { timestamp } from './timestamp'
import { Button, Icon, Problem, T, s } from './ui'

type Props = {
    request: Request
    base: string
    bots: { id: string; name: string }[]
    /** One page's lines. Without it, the lines of the whole base. */
    page?: { id: string; title: string }
    close: () => void
    /** A change was undone, so the pages behind this sheet are read again. */
    undone: () => void
    openMessage: (place: { thread: string }) => void
}

/** What was changed, by whom, and Undo for every line of it. */
export default function KnowledgeHistory({ request, base, bots, page, close, undone, openMessage }: Props) {
    const [changes, set] = useState<PageChange[]>()
    const [older, setOlder] = useState<number | null>(null)
    const [earlier, seeEarlier] = useState(false)
    const [problem, report] = useState('')
    const [loading, wait] = useState(true)
    const [attempt, again] = useState(0)
    const { said, say, busy, act } = useOutcome()
    const read = (before?: number) => request<PageHistory>('knowledgeHistory', { base, page: page?.id, before })
    const start = React.useEffectEvent(() => read())
    useEffect(() => {
        let active = true
        wait(true)
        report('')
        start().then(answer => {
            if (!active) return
            set(answer.changes)
            setOlder(answer.older)
            seeEarlier(false)
        }, reason => { if (active) report(failure(reason)) }).finally(() => { if (active) wait(false) })
        return () => { active = false }
    }, [attempt])
    function more() {
        if (loading || older === null) return
        wait(true)
        report('')
        read(older).then(answer => {
            set([...changes ?? [], ...answer.changes])
            setOlder(answer.older)
            seeEarlier(true)
        }, reason => report(failure(reason))).finally(() => wait(false))
    }
    function undo(change: string, words = 'Change undone.') {
        act(() => request<ChangedPage>('undoKnowledgeChange', { base, change }), ({ changeId }) => {
            say({ text: words, undo: changeId ? () => undo(changeId) : undefined })
            again(count => count + 1)
            undone()
        }, failure)
    }
    const rows = changes && historyRows(changes, bots)
    return (
        <Sheet title={page ? 'History of ' + page.title : 'History'} close={close}
            footer={<Outcome said={said} busy={busy} close={() => say(undefined)} />}>
            <ScrollView style={s.fill} contentContainerStyle={{ padding: layout.space }}>
                {rows?.map(row => (
                    <Line key={row.key} {...{ row, request, base, busy, openMessage }} undo={() => undo(row.lines.at(-1)!.id,
                        changedSince(row, changes!) ? 'Change undone. Pages that changed since are left as they are.' : undefined)} />
                ))}
                {rows && !rows.length && <T>No page has been changed yet.</T>}
                {problem ? <View style={s.group}>
                    <Problem text={'DroverHand could not load the history. ' + problem}
                        retry={() => changes && older !== null ? more() : again(count => count + 1)} />
                </View> : loading ? !busy && <Pending>Loading the history.</Pending>
                : older !== null ? <Button title="Show earlier changes" press={more} style={s.listAction} />
                : earlier && <T kind="sub">That is the start of the history.</T>}
            </ScrollView>
        </Sheet>
    )
}

function Line({ row, request, base, busy, undo, openMessage }: {
    row: HistoryRow
    busy: boolean
    undo: () => void
} & Pick<Props, 'request' | 'base' | 'openMessage'>) {
    const c = useTheme()
    const [open, show] = useState(false)
    const first = row.lines.at(-1)!
    return (
        <View style={{ borderBottomWidth: layout.line, borderColor: c.line, paddingVertical: layout.small }}>
            <View style={s.row}>
                <Button title={row.sentence} expanded={open} press={() => show(!open)}
                    style={[s.fill, s.row, { justifyContent: 'flex-start', paddingHorizontal: 0 }]}>
                    <View style={{ transform: [{ rotate: open ? '90deg' : '0deg' }] }}>
                        <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                    </View>
                    <View style={s.fill}>
                        <T lines={open ? undefined : 3}>{row.sentence}</T>
                        <T kind="sub">{timestamp(first.at, Date.now())}</T>
                    </View>
                </Button>
                <Button title={'Undo: ' + row.sentence} label="Undo" disabled={busy} press={undo} />
            </View>
            {!!first.threadId && <View style={{ paddingLeft: layout.section }}>
                <TextLink title="Open the conversation" press={() => openMessage({ thread: first.threadId! })} />
            </View>}
            {open && row.lines.map(line => <Compared key={line.id} change={line.id} title={row.lines.length > 1 ? line.title : ''}
                {...{ request, base }} />)}
        </View>
    )
}

function Compared({ request, base, change, title }: { request: Request; base: string; change: string; title: string }) {
    const [detail, set] = useState<PageChangeDetail>()
    const [problem, report] = useState('')
    const [attempt, again] = useState(0)
    useEffect(() => {
        let active = true
        report('')
        request<PageChangeDetail>('knowledgeChange', { base, change })
            .then(answer => { if (active) set(answer) }, reason => { if (active) report(failure(reason)) })
        return () => { active = false }
    }, [request, base, change, attempt])
    if (problem) return <Problem text={problem} retry={() => again(count => count + 1)} />
    if (!detail) return <Pending>Loading the change.</Pending>
    return (
        <View style={{ paddingLeft: layout.section, paddingVertical: layout.gap, gap: layout.gap }}>
            {!!title && <T kind="name">{title}</T>}
            <Versions {...detail} />
        </View>
    )
}

function Versions({ before, after }: { before: PageVersion | null; after: PageVersion | null }) {
    if (before && after) return comparedPages(before, after).map(({ kind, text }, index) =>
        kind === 'same' ? <T key={index} kind="mono" select lines={12}>{text}</T>
            : <Changed key={index} label={kind === 'before' ? 'Before' : 'After'} text={text} />)
    const only = before ?? after
    const text = only ? [only.title, only.path, '', only.text].join('\n') : ''
    return <>
        {before ? <Changed label="Before" text={text} /> : <T>There was no page before.</T>}
        {after ? <Changed label="After" text={text} /> : <T>There is no page after.</T>}
    </>
}

function Changed({ label, text }: { label: string; text: string }) {
    const c = useTheme()
    return (
        <View role="group" accessibilityLabel={label} style={{ backgroundColor: c.card, borderRadius: layout.control, padding: layout.gap }}>
            <T kind="sub">{label}</T>
            <T kind="mono" select>{text || ' '}</T>
        </View>
    )
}
