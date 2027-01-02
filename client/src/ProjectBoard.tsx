import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, View, useWindowDimensions } from 'react-native'
import { type Bot, type Request, failure } from './client'
import { layout, useTheme } from './theme'
import { Button, Input, Problem, Row, T, s } from './ui'
import { Pending } from './Feedback'
import { Choices } from './EditorChoices'
import { Select, Sheet } from './KnowledgePieces'
import { guardBrowserExit } from './bridge'
import { newUuid } from './uuid'

const stages = {
    planned: 'Planned', working: 'Working', blocked: 'Blocked', complete: 'Complete', dropped: 'Dropped',
}
type Stage = keyof typeof stages
const columns = ['planned', 'working', 'blocked', 'complete'] as Stage[]
const choices = columns.map(id => ({ id, name: stages[id] }))
type Card = {
    number: number
    title: string
    stage: Stage
    blocked: string
    botId: string | null
    memberId: string | null
    revision: number
    resumeStage: 'planned' | 'working' | null
    needsReview: boolean
    reviewUserId: string | null
    hasLiveRun: boolean
    liveRunId: string | null
    liveThreadId: string | null
    assigneeUnavailable: boolean
}
type Detail = Card & {
    body: string
    summary: string
    parents: number[]
    comments: { id: string; author: string; body: string; createdAt: string }[]
    more: boolean
}
type Person = { id: string; userId: string; name: string }
export type Board = {
    repositoriesAllowed: boolean
    cards: Card[]
    members: Person[]
    droppedCount: number
    closedAt: string | null
}
type Props = {
    request: Request
    project: string
    bots: Bot[]
    userId?: string
    closed?: boolean
    openRun?: (thread: string) => Promise<void>
    openCard?: number
    onCardOpened?: () => void
    onCardClosed?: () => void
    initialBoard?: Board
    initialBoardError?: string
    stoppedThreadId?: string
    eventId?: string
    reviewLinks?: () => void
}
const heading = (card: Card) => 'P-' + card.number + ' ' + card.title

export default function ProjectBoard({ request, project, bots, manage, userId, closed, openRun, openCard, onCardOpened, onCardClosed, initialBoard, initialBoardError, stoppedThreadId, eventId, reviewLinks }: Props & { manage: boolean }) {
    const [board, show] = useState<Board | undefined>(initialBoard)
    const [error, report] = useState(initialBoardError ?? '')
    const [retry, refresh] = useState(0)
    const [column, choose] = useState<Stage>('planned')
    const [selected, open] = useState<number | undefined>()
    const consumedCard = useRef<number | undefined>(undefined)
    const [width, measure] = useState(0)
    const { fontScale } = useWindowDimensions()
    const wide = width >= layout.split * fontScale
    const c = useTheme()
    useEffect(() => {
        if (openCard !== undefined && consumedCard.current !== openCard) {
            consumedCard.current = openCard
            open(openCard)
            onCardOpened?.()
        } else if (openCard === undefined) {
            consumedCard.current = undefined
        }
    }, [openCard, onCardOpened])
    useEffect(() => {
        if (retry === 0 && (initialBoard || initialBoardError)) {
            show(initialBoard)
            report(initialBoardError ?? '')
            return
        }
        let current = true
        if (!initialBoard) show(undefined)
        report('')
        request<Board>('projectBoard', { project }).then(result => {
            if (current) show(result)
        }).catch(reason => { if (current) report(failure(reason)) })
        return () => { current = false }
    }, [request, project, retry, initialBoard, initialBoardError])
    if (error) return <Problem text={error} retry={() => refresh(n => n + 1)} />
    if (!board) return <Pending>Loading board…</Pending>
    function assignee(card: Card) {
        if (card.assigneeUnavailable) return 'Assignee unavailable'
        return card.botId ? bots.find(bot => bot.id === card.botId)?.name
            : card.memberId ? board?.members.find(person => person.id === card.memberId)?.name
            : undefined
    }
    const history = column === 'dropped'
    const frozen = closed || !!board.closedAt
    const counts = Object.fromEntries(columns.map(stage => [stage, board.cards.filter(card => card.stage === stage).length]))
    const selector = [...columns, 'dropped' as Stage].map(id => ({
        id, name: stages[id] + ' (' + (id === 'dropped' ? board.droppedCount : counts[id]) + ')',
    }))
    return (
        <View style={s.fill} onLayout={e => measure(e.nativeEvent.layout.width)}>
            <ScrollView contentContainerStyle={s.inset}>
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    {!frozen && <Button title="Add work" primary mark="Plus" press={() => open(0)} />}
                    {wide && (history || board.droppedCount > 0) &&
                        <Button title={history ? 'Show board' : 'Show dropped work'}
                            press={() => choose(history ? 'planned' : 'dropped')} />}
                </View>
                {!wide && <>
                    <T kind="name">Column</T>
                    <Select title="Column" value={column} choices={selector} choose={id => choose(id as Stage)} />
                </>}
                {!board.cards.filter(card => card.stage !== 'dropped').length && !history ?
                    <T>Add work to plan this project.</T> :
                    <View style={{ flexDirection: 'row', gap: layout.gap, alignItems: 'flex-start' }}>
                        {(wide && !history ? columns : [column]).map(stage => {
                            const cards = board.cards.filter(card => card.stage === stage)
                            return <View key={stage} style={[s.fill, { gap: layout.gap, minWidth: 0 }]}>
                                {wide && <T kind="name">{stages[stage]}</T>}
                                {!cards.length && <T kind="sub">No work here.</T>}
                                {cards.map(card => (
                                    <View key={card.number} style={{ backgroundColor: c.card, borderRadius: layout.card }}>
                                        <Row title={heading(card)} wrap detail={assignee(card)} press={() => open(card.number)} />
                                        {card.needsReview && <View style={{ padding: layout.gap }}>
                                            <T color={c.warning}>Needs review</T>
                                        </View>}
                                        {card.hasLiveRun && <View style={{ padding: layout.gap }}>
                                            <T color={c.live}>Working now</T>
                                        </View>}
                                        {!!card.blocked && <View style={{ padding: layout.gap }}>
                                            <T color={c.error}>Blocked: {card.blocked}</T>
                                        </View>}
                                    </View>
                                ))}
                            </View>
                        })}
                    </View>}
            </ScrollView>
            {selected !== undefined && <CardEditor {...{ request, project, bots, board, userId, openRun, frozen, manage,
                stoppedThreadId: selected === openCard ? stoppedThreadId : undefined,
                eventId: selected === openCard ? eventId : undefined,
                reviewLinks }}
                number={selected}
                close={saved => {
                    open(undefined)
                    onCardClosed?.()
                    if (saved) {
                        choose(saved.stage === 'dropped' ? 'dropped' : saved.stage)
                        refresh(n => n + 1)
                    }
                }} />}
        </View>
    )
}

function CardEditor({ request, project, bots, board, number, close, userId, openRun, frozen, manage, stoppedThreadId, eventId, reviewLinks }: Props & {
    board: Board; number: number; close: (saved?: Detail) => void; frozen: boolean; manage: boolean
}) {
    const [requestId] = useState(newUuid)
    const [original, loaded] = useState<Detail>()
    const [card, change] = useState<Detail>()
    const [title, name] = useState('')
    const [body, describe] = useState('')
    const [comment, write] = useState('')
    const [reviewNote, note] = useState('')
    const [error, report] = useState('')
    const [busy, working] = useState(false)
    const [retry, reload] = useState(0)
    const [discard, confirm] = useState<'close' | 'reload'>()
    const active = useRef(false)
    const savedCard = useRef<Detail>(undefined)
    const scope = { project, number }
    const history = original?.stage === 'complete' || original?.stage === 'dropped'
    const closed = frozen || history
    const cardDirty = original ? JSON.stringify({
        title: original.title, body: original.body, stage: original.stage, blocked: original.blocked,
        summary: original.summary, memberId: original.memberId, botId: original.botId, parents: original.parents,
        needsReview: original.needsReview, reviewUserId: original.reviewUserId,
    }) !== JSON.stringify(card && {
        title: card.title, body: card.body, stage: card.stage, blocked: card.blocked,
        summary: card.summary, memberId: card.memberId, botId: card.botId, parents: card.parents,
        needsReview: card.needsReview, reviewUserId: card.reviewUserId,
    }) : !!(title || body)
    const commentDirty = !!comment.trim()
    const reviewNoteDirty = !!reviewNote.trim()
    const dirty = cardDirty || commentDirty || reviewNoteDirty
    const [pending, waitFor] = useState<'unblock' | 'accept' | 'changes' | 'drop' | 'open' | 'cancel' | 'save' | 'comment'>()
    const [dropping, setDropping] = useState(false)
    useEffect(() => (dirty || busy ? guardBrowserExit() : undefined), [dirty, busy])
    useEffect(() => {
        if (!number) return
        let current = true
        report('')
        request<Detail>('readBoardCard', { project, number }).then(result => {
            if (current) { loaded(result); change(result) }
        }).catch(reason => { if (current) report(failure(reason)) })
        return () => { current = false }
    }, [number, project, request, retry])
    async function run(task: () => Promise<void>) {
        if (active.current) return
        active.current = true
        working(true)
        report('')
        try { await task() }
        catch (reason) { report(failure(reason)) }
        finally { active.current = false; working(false) }
    }
    function payload(next: Detail) {
        return {
            revision: next.revision, title: next.title, body: next.body, stage: next.stage,
            blocked: next.blocked, summary: next.summary, memberId: next.memberId, botId: next.botId,
            parents: next.parents, needsReview: next.needsReview, reviewUserId: next.reviewUserId,
        }
    }
    function save(startBot = false) {
        const keepsReview = !!card && (card.stage === 'working' || card.stage === 'blocked')
            && card.needsReview && card.reviewUserId === userId
        if (!startBot && (commentDirty || (reviewNoteDirty && !keepsReview))) {
            waitFor('save')
            return
        }
        run(async () => {
            if (!card) {
                const result = await request<Detail>('createBoardCard', { project, body: { requestId, title, body } })
                if (result.title !== title.trim() || result.body !== body.trim()) {
                    report('The earlier request was saved as P-' + result.number + '. Copy your changes before reopening that card.')
                    return
                }
                return close(result)
            }
            const saved = await request<Detail>('editBoardCard', { ...scope, body: startBot ? { ...payload(card), startBot } : payload(card) })
            if (!startBot && reviewNoteDirty && saved.needsReview && saved.reviewUserId === userId
                && (saved.stage === 'working' || saved.stage === 'blocked')) {
                savedCard.current = saved
                loaded(saved)
                change(saved)
                return
            }
            close(saved)
        })
    }
    function discuss(older: boolean) {
        if (!card) return
        if (!older && (cardDirty || reviewNoteDirty)) {
            waitFor('comment')
            return
        }
        run(async () => {
            const result = older
                ? await request<Detail>('readBoardCard', { ...scope, before: card.comments.at(-1)?.id })
                : await request<Detail>('commentOnBoardCard', { ...scope, body: { body: comment } })
            const update = { comments: older ? [...card.comments, ...result.comments] : result.comments, more: result.more }
            change({ ...card, ...update })
            if (original) loaded({ ...original, ...update })
            if (!older) write('')
        })
    }
    const editing = !!card || !number
    const candidates = board.cards.filter(row => row.number !== number && row.stage !== 'dropped')
    const reviewer = !!original && !!userId && original.reviewUserId === userId
    const unfinished = original?.parents.filter(parent => board.cards.find(row => row.number === parent)?.stage !== 'complete') ?? []
    const assignedBot = original?.botId ? bots.find(bot => bot.id === original.botId) : undefined
    const ready = !!original && original.stage === 'planned' && !original.blocked && !!assignedBot
        && !original.assigneeUnavailable && unfinished.length === 0 && !dirty
    const historyCard = original?.stage === 'complete' || original?.stage === 'dropped'
    function guarded(action: 'unblock' | 'accept' | 'changes' | 'drop' | 'open' | 'cancel', task: () => void, hold = dirty) {
        if (hold) {
            waitFor(action)
            return
        }
        task()
    }
    const pendingReview = !!original?.needsReview && original.reviewUserId !== userId
    const canDrop = !!original && original.stage !== 'blocked' && !pendingReview
    return (
        <Sheet title={number ? 'Work P-' + number : 'Add work'} busy={busy}
            close={() => dirty ? confirm('close') : close(savedCard.current)}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
                {discard ? <>
                    <T>Discard your unsaved changes?</T>
                    <Button title="Keep editing" press={() => confirm(undefined)} />
                    <Button title="Discard changes" destructive press={() => {
                        if (discard === 'close') return close(savedCard.current)
                        confirm(undefined)
                        loaded(undefined)
                        change(undefined)
                        write('')
                        note('')
                        reload(n => n + 1)
                    }} />
                </> : pending ? <>
                    <T>Save or discard your unsaved changes before continuing.</T>
                    <Button title="Keep editing" press={() => waitFor(undefined)} />
                    <Button title="Discard changes" destructive press={() => {
                        if (original) change(original)
                        write('')
                        note('')
                        waitFor(undefined)
                    }} />
                </> : dropping && original ? <>
                    {!!error && <Problem text={error} />}
                    <T>Drop this card? It stays in history.</T>
                    <Button title="Keep card" disabled={busy} press={() => { report(''); setDropping(false) }} />
                    <Button title="Drop card" destructive disabled={busy} press={() => run(async () => {
                        close(await request<Detail>('editBoardCard', { ...scope, body: payload({ ...original, stage: 'dropped', blocked: '', summary: '' }) }))
                    })} />
                </> : <>
                    {!!error && <Problem text={error} retry={!editing ? () => reload(n => n + 1) : undefined} />}
                    {!!error && !!card && <Button title="Reload card" press={() => {
                        if (dirty) return confirm('reload')
                        loaded(undefined)
                        change(undefined)
                        write('')
                        note('')
                        reload(n => n + 1)
                    }} />}
                    {!editing && !error && <Pending>Loading card…</Pending>}
                    {editing && !closed && <>
                        <T kind="name">Title</T>
                        <Input label="Card title" value={card?.title ?? title} editable={!busy} maxLength={200}
                            onChangeText={value => card ? change({ ...card, title: value }) : name(value)} />
                        <T kind="name">Description</T>
                        <Input label="Card description" multiline value={card?.body ?? body} editable={!busy} maxLength={8000}
                            onChangeText={value => card ? change({ ...card, body: value }) : describe(value)} />
                    </>}
                    {card && (closed ? <>
                        <T kind="name">{card.title}</T>
                        <T>{stages[card.stage]}</T>
                        {!!card.body && <T select>{card.body}</T>}
                        {!!card.summary && <T select>{card.summary}</T>}
                        {!!card.blocked && <T>Blocked: {card.blocked}</T>}
                    </> : <>
                        {original?.stage === 'blocked' ? <>
                            <T kind="sub">Unblock returns this work to {stages[original.resumeStage ?? 'planned']}.</T>
                            <Button title="Unblock" disabled={busy} press={() => guarded('unblock', () => run(async () => {
                                close(await request<Detail>('unblockBoardCard', { ...scope, body: { revision: original.revision } }))
                            }))} />
                        </> : <>
                            <T kind="name">Move to</T>
                            <Select title="Move to" value={card.stage} choices={choices} disabled={busy}
                                choose={stage => change({
                                    ...card, stage: stage as Stage,
                                    summary: stage === 'complete' ? card.summary : '',
                                    blocked: stage === 'blocked' ? card.blocked : '',
                                })} />
                        </>}
                        {card.stage === 'blocked' && <>
                            <T kind="name">Blocked reason</T>
                            <Input label="Blocked reason" value={card.blocked} editable={!busy} maxLength={500}
                                onChangeText={blocked => change({ ...card, blocked })} />
                        </>}
                        {card.stage === 'complete' && <>
                            <T kind="name">Completion summary</T>
                            <Input label="Completion summary" multiline editable={!busy} value={card.summary}
                                onChangeText={summary => change({ ...card, summary })} maxLength={2000} />
                        </>}
                        <T kind="name">Assignee</T>
                        {card.assigneeUnavailable && <T>Assignee unavailable</T>}
                        <Select title="Assignee" disabled={busy} value={card.memberId ?? card.botId ?? ''}
                            choices={[{ id: '', name: 'Unassigned' }, ...board.members.map(m => ({ id: m.id, name: m.name, detail: 'Person' })),
                                ...bots.map(b => ({ id: b.id, name: b.name, detail: 'Bot' }))]}
                            choose={id => change({ ...card, memberId: board.members.some(m => m.id === id) ? id : null,
                                botId: bots.some(bot => bot.id === id) ? id : null })} />
                        <T kind="name">Review</T>
                        {original?.needsReview ? <>
                            {board.members.some(person => person.userId === original.reviewUserId) ?
                                <T>Waiting for {board.members.find(person => person.userId === original.reviewUserId)?.name ?? 'the named reviewer'}.</T> :
                                <>
                                    <T>Reviewer unavailable</T>
                                    {manage && <Select title="Reviewer" disabled={busy}
                                        value={card.reviewUserId ?? ''}
                                        choices={[{ id: '', name: 'No review' }, ...board.members.map(m => ({ id: m.userId, name: m.name }))]}
                                        choose={id => change({ ...card, needsReview: !!id, reviewUserId: id || null })} />}
                                </>}
                        </> : <Select title="Reviewer" disabled={busy || (card.stage !== 'working' && card.stage !== 'blocked')}
                            value={card.reviewUserId ?? ''}
                            choices={[{ id: '', name: 'No review' }, ...board.members.map(m => ({ id: m.userId, name: m.name }))]}
                            choose={id => change({ ...card, needsReview: !!id, reviewUserId: id || null })} />}
                        {!!candidates.length && <Choices title="Prerequisites" disabled={busy}
                            items={candidates.map(row => ({ label: heading(row), value: String(row.number), detail: stages[row.stage] }))}
                            value={card.parents.map(String)} choose={id => change({ ...card, parents: card.parents.includes(+id)
                                ? card.parents.filter(n => n !== +id) : [...card.parents, +id] })} />}
                    </>)}
                    {editing && !closed && <Button title={number ? 'Save card' : 'Create card'} primary press={() => save()}
                        disabled={busy || !cardDirty || !(card?.title ?? title).trim()} />}
                    {card && !closed && dirty && card.hasLiveRun &&
                        <T>Saving this change can stop the live bot run.</T>}
                    {!!original && original.stage === 'planned' && !closed && unfinished.length > 0 &&
                        <T>Finish {unfinished.map(parent => 'P-' + parent).join(', ')} before starting this card.</T>}
                    {ready && !closed && <>
                        <T>Start a private run with the assigned bot. You approve each update it shares.</T>
                        <Button title="Start bot" disabled={busy || commentDirty || reviewNoteDirty} press={() => save(true)} />
                    </>}
                    {original?.needsReview && reviewer && !frozen && !historyCard && <>
                        <T kind="name">Needs review</T>
                        <Input label="Review comment" multiline editable={!busy} maxLength={4000} value={reviewNote} onChangeText={note} />
                        <Button title="Accept review" disabled={busy} press={() => guarded('accept', () => run(async () => {
                            close(await request<Detail>('reviewBoardCard', { ...scope, body: {
                                revision: original.revision, decision: 'accept', comment: reviewNote,
                            } }))
                        }), cardDirty || commentDirty)} />
                        <Button title="Request changes" disabled={busy} press={() => guarded('changes', () => run(async () => {
                            close(await request<Detail>('reviewBoardCard', { ...scope, body: {
                                revision: original.revision, decision: 'request_changes', comment: reviewNote,
                            } }))
                        }), cardDirty || commentDirty)} />
                    </>}
                    {original && !closed && !historyCard && canDrop && <>
                        <Button title="Drop card" destructive disabled={busy} press={() => guarded('drop', () => setDropping(true))} />
                    </>}
                    {card?.hasLiveRun && <T>Working now</T>}
                    {(card?.liveThreadId || stoppedThreadId) && openRun &&
                        <Button title="Open run" disabled={busy} press={() => guarded('open', () => run(async () => {
                            await openRun(card?.liveThreadId || stoppedThreadId!)
                        }))} />}
                    {eventId && reviewLinks &&
                        <Button title="Review repository links" disabled={busy} press={() => guarded('open', reviewLinks)} />}
                    {card?.liveRunId &&
                        <Button title="Cancel run" disabled={busy} press={() => guarded('cancel', () => run(async () => {
                            await request('stop', { run: card.liveRunId })
                            reload(n => n + 1)
                        }))} />}
                    {card && <>
                        <T kind="name">Comments</T>
                        {!frozen && !history && <>
                            <Input label="Shared comment" multiline editable={!busy} maxLength={4000} value={comment} onChangeText={write} />
                            <Button title="Post comment" disabled={!commentDirty || busy} press={() => discuss(false)} />
                        </>}
                        {card.comments.map(entry => <View key={entry.id} style={s.group}>
                            <T kind="name">{entry.author}</T>
                            <T kind="sub">{new Date(entry.createdAt).toLocaleString()}</T>
                            <T select>{entry.body}</T>
                        </View>)}
                        {card.more && <Button title="Load earlier comments" disabled={busy} press={() => discuss(true)} />}
                    </>}
                </>}
            </ScrollView>
        </Sheet>
    )
}
