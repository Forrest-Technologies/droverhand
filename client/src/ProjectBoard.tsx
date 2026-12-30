import BoardRepositories from './BoardRepositories'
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
    backlog: 'Backlog', ready: 'Ready', working: 'In progress', review: 'Review', done: 'Done', dropped: 'Dropped',
}
type Stage = keyof typeof stages
const columns = Object.keys(stages) as Stage[]
const choices = columns.map(id => ({ id, name: stages[id] }))
type Card = {
    number: number
    title: string
    stage: Stage
    blocked: string
    botId: string | null
    memberId: string | null
    revision: number
}
type Detail = Card & {
    body: string
    summary: string
    parents: number[]
    comments: { id: string; author: string; body: string; createdAt: string }[]
    more: boolean
}
type Board = { repositoriesAllowed: boolean; cards: Card[]; members: { id: string; name: string }[] }
type Props = { request: Request; project: string; bots: Bot[] }
const heading = (card: Card) => 'P-' + card.number + ' ' + card.title

export default function ProjectBoard({ request, project, bots, manage }: Props & { manage: boolean }) {
    const [repositories, connect] = useState(false)
    const [board, show] = useState<Board>()
    const [error, report] = useState('')
    const [retry, refresh] = useState(0)
    const [column, choose] = useState<Stage>('backlog')
    const [selected, open] = useState<number>()
    const [width, measure] = useState(0)
    const { fontScale } = useWindowDimensions()
    const wide = width >= layout.split * fontScale
    const c = useTheme()
    useEffect(() => {
        let current = true
        show(undefined)
        report('')
        request<Board>('projectBoard', { project }).then(result => {
            if (current) show(result)
        }).catch(reason => { if (current) report(failure(reason)) })
        return () => { current = false }
    }, [request, project, retry])
    if (error) return <Problem text={error} retry={() => refresh(n => n + 1)} />
    if (!board) return <Pending>Loading board…</Pending>
    function assignee(card: Card) {
        return card.botId ? bots.find(bot => bot.id === card.botId)?.name ?? 'Bot unavailable'
            : card.memberId ? board?.members.find(person => person.id === card.memberId)?.name ?? 'Member unavailable'
            : undefined
    }
    const history = column === 'dropped'
    return (
        <View style={s.fill} onLayout={e => measure(e.nativeEvent.layout.width)}>
            <ScrollView contentContainerStyle={s.inset}>
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="Add card" primary mark="Plus" press={() => open(0)} />
                    {board.repositoriesAllowed && <Button title="View repositories" press={() => connect(true)} />}
                    {wide && (history || board.cards.some(card => card.stage === 'dropped')) &&
                        <Button title={history ? 'Show board' : 'Show dropped cards'}
                            press={() => choose(history ? 'backlog' : 'dropped')} />}
                </View>
                {!wide && <>
                    <T kind="name">Column</T>
                    <Select title="Column" value={column} choices={choices} choose={id => choose(id as Stage)} />
                </>}
                {!board.cards.length ? <T>Add the first card to plan work with your space.</T> :
                    <View style={{ flexDirection: 'row', gap: layout.gap, alignItems: 'flex-start' }}>
                        {(wide && !history ? columns.slice(0, -1) : [column]).map(stage => {
                            const cards = board.cards.filter(card => card.stage === stage)
                            return <View key={stage} style={[s.fill, { gap: layout.gap, minWidth: 0 }]}>
                                {wide && <T kind="name">{stages[stage]}</T>}
                                {!cards.length && <T kind="sub">No cards here.</T>}
                                {cards.map(card => (
                                    <View key={card.number} style={{ backgroundColor: c.card, borderRadius: layout.card }}>
                                        <Row title={heading(card)} wrap detail={assignee(card)} press={() => open(card.number)} />
                                        {!!card.blocked && <View style={{ padding: layout.gap }}>
                                            <T color={c.error}>Blocked — {card.blocked}</T>
                                        </View>}
                                    </View>
                                ))}
                            </View>
                        })}
                    </View>}
            </ScrollView>
            {repositories && <BoardRepositories {...{ request, project, manage, bots }}
                close={() => { connect(false); refresh(n => n + 1) }} />}
            {selected !== undefined && <CardEditor {...{ request, project, bots, board }} number={selected}
                close={saved => {
                    open(undefined)
                    if (saved) {
                        choose(saved.stage)
                        refresh(n => n + 1)
                    }
                }} />}
        </View>
    )
}

function CardEditor({ request, project, bots, board, number, close }: Props & {
    board: Board; number: number; close: (saved?: Detail) => void
}) {
    const [requestId] = useState(newUuid)
    const [original, loaded] = useState<Detail>()
    const [card, change] = useState<Detail>()
    const [title, name] = useState('')
    const [body, describe] = useState('')
    const [comment, write] = useState('')
    const [error, report] = useState('')
    const [busy, working] = useState(false)
    const [retry, reload] = useState(0)
    const [discard, confirm] = useState<'close' | 'reload'>()
    const active = useRef(false)
    const scope = { project, number }
    const closed = original?.stage === 'done' || original?.stage === 'dropped'
    const dirty = original ? JSON.stringify(original) !== JSON.stringify(card) : !!(title || body)
    useEffect(() => (dirty || comment || busy ? guardBrowserExit() : undefined), [dirty, !!comment, busy])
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
    function save(startBot = false) {
        run(async () => {
            if (!card) {
                const result = await request<Detail>('createBoardCard', { project, body: { requestId, title, body } })
                if (result.title !== title.trim() || result.body !== body.trim()) {
                    report('The earlier request was saved as P-' + result.number + '. Copy your changes before reopening that card.')
                    return
                }
                return close(result)
            }
            const { number: id, comments, more, ...fields } = card
            close(await request<Detail>('editBoardCard', { ...scope, body: startBot ? { ...fields, startBot } : fields }))
        })
    }
    function discuss(older: boolean) {
        if (!card) return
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
    return (
        <Sheet title={number ? 'Card P-' + number : 'Add card'} busy={busy}
            close={() => dirty || comment ? confirm('close') : close()}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
                {discard ? <>
                    <T>Discard your unsaved changes?</T>
                    <Button title="Keep editing" press={() => confirm(undefined)} />
                    <Button title="Discard changes" destructive press={() => {
                        if (discard === 'close') return close()
                        confirm(undefined)
                        loaded(undefined)
                        change(undefined)
                        write('')
                        reload(n => n + 1)
                    }} />
                </> : <>
                    {!!error && <Problem text={error} retry={!editing ? () => reload(n => n + 1) : undefined} />}
                    {!!error && !!card && <Button title="Reload card" press={() => confirm('reload')} />}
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
                    </> : <>
                        <T kind="name">Move to</T>
                        <Select title="Move to" value={card.stage} choices={choices} disabled={busy}
                            choose={stage => change({ ...card, stage: stage as Stage, summary: stage === 'done' ? card.summary : '' })} />
                        {card.stage === 'done' && <>
                            <T kind="name">Completion summary</T>
                            <Input label="Completion summary" multiline editable={!busy} value={card.summary}
                                onChangeText={summary => change({ ...card, summary })} maxLength={2000} />
                        </>}
                        <T kind="name">Assignee</T>
                        <Select title="Assignee" disabled={busy} value={card.memberId ?? card.botId ?? ''}
                            choices={[{ id: '', name: 'Unassigned' }, ...board.members.map(m => ({ ...m, detail: 'Person' })),
                                ...bots.map(b => ({ id: b.id, name: b.name, detail: 'Bot' }))]}
                            choose={id => change({ ...card, memberId: board.members.some(m => m.id === id) ? id : null,
                                botId: bots.some(bot => bot.id === id) ? id : null })} />
                        <T kind="name">Blocked reason</T>
                        <Input label="Blocked reason" value={card.blocked} editable={!busy} maxLength={500}
                            onChangeText={blocked => change({ ...card, blocked })} />
                        {!!candidates.length && <Choices title="Prerequisites" disabled={busy}
                            items={candidates.map(row => ({ label: heading(row), value: String(row.number), detail: stages[row.stage] }))}
                            value={card.parents.map(String)} choose={id => change({ ...card, parents: card.parents.includes(+id)
                                ? card.parents.filter(n => n !== +id) : [...card.parents, +id] })} />}
                    </>)}
                    {editing && !closed && <Button title={number ? 'Save card' : 'Create card'} primary press={() => save()}
                        disabled={busy || !dirty || !!comment || !(card?.title ?? title).trim()} />}
                    {card?.stage === 'ready' && bots.some(bot => bot.id === card.botId) && !card.blocked && !dirty && <>
                        <T>Start a private run with the assigned bot. You approve each update it shares.</T>
                        <Button title="Start bot" disabled={busy || !!comment} press={() => save(true)} />
                    </>}
                    {card && <>
                        <T kind="name">Comments</T>
                        <Input label="Shared comment" multiline editable={!busy} maxLength={4000} value={comment} onChangeText={write} />
                        <Button title="Post comment" disabled={!comment.trim() || busy} press={() => discuss(false)} />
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
