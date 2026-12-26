import SectionPane from './SectionPane'
import { Pending } from './Feedback'
import type { RecordsTab } from './screenRoutes'
import Initiative from './Initiative'
import React, { useEffect, useState } from 'react'
import { FlatList, View } from 'react-native'
import { failure, label, type Request, type Thread, type Bot } from './client'
import { stateOf, removable, type SidePage } from './chatIndex'
import { ordered } from './outbox'
import { useTheme } from './theme'
import { Button, Face, Row, Problem, T, s, Icon } from './ui'

import BotRecords from './BotRecords'
type Props = {
    openSource: (place: { threadId: string; messageId: string }) => void
    tab: RecordsTab
    setTab: (tab: RecordsTab) => void
    hasMain: boolean
    configure?: () => void
    create: () => void
    bot: Bot
    /** The signed-in person's name. */
    person: string
    scope: string
    request: Request
    show: (t: Thread, focus?: string) => void
    open: () => void
    deleted: (thread: string) => void
}
type Before = SidePage['older']
export default function SideChats({
    openSource,
    tab, setTab, hasMain,
    configure,
    create,
    bot,
    person,
    scope,
    request,
    show,
    open,
    deleted,
}: Props) {
    const c = useTheme()
    const paused = bot.status === 'paused'
    const [history, setHistory] = useState<Before[]>([undefined])
    const [page, setPage] = useState<SidePage>()
    const [busy, setBusy] = useState(false),
        [error, setError] = useState('')
    const [confirm, ask] = useState<Thread>()
    useEffect(() => {
        let live = true
        setPage(undefined)
        setError('')
        request<SidePage>('sideChats', { bot: bot.id, before: history.at(-1) })
            .then((result) => {
                if (live) setPage(result)
            })
            .catch((e) => {
                if (live) setError(failure(e))
            })
        return () => {
            live = false
        }
    }, [bot.id, request, history])
    async function remove(t: Thread) {
        if (!removable(t) || busy) return
        setBusy(true)
        setError('')
        try {
            const thread = t.id
            const saved = await ordered(scope + thread, async () => {
                await request('deleteSide', { thread })
                return Promise.allSettled(
                    ['saveDraft', 'saveParts'].map((action) => request(action, { thread, text: '' })),
                )
            })
            deleted(thread)
            ask(undefined)
            setPage((prev) => prev && { ...prev, chats: prev.chats.filter((v) => v.id !== thread) })
            if (saved.some((r) => r.status === 'rejected'))
                setError('Chat deleted. Local draft storage could not be cleared.')
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    if (confirm)
        return (
            <FlatList
                data={[confirm]}
                keyExtractor={(t) => t.id}
                contentContainerStyle={s.page}
                renderItem={({ item: t }) => (
                    <View style={s.group}>
                        <T kind="title">Delete side chat?</T>
                        <T kind="name">{label(t)}</T>
                        <T kind="sub">{new Date(t.lastActivityAt).toLocaleString()}</T>
                        <T>
                            This permanently deletes the chat, its messages and your local draft. Usage
                            records stay. You can’t undo this.
                        </T>
                        {!!error && <Problem text={error} />}
                        <View style={[s.row, { flexWrap: 'wrap' }]}>
                            <Button
                                title="Keep chat"
                                disabled={busy}
                                press={() => {
                                    ask(undefined)
                                    setError('')
                                }}
                            />
                            <Button
                                title="Delete side chat"
                                disabled={busy}
                                style={{ backgroundColor: c.panel }}
                                press={() => remove(t)}
                            >
                                <T kind="name" color={c.error}>
                                    Delete side chat
                                </T>
                            </Button>
                        </View>
                    </View>
                )}
            />
        )
    return (
        <SectionPane tabs={
            <>
                {(['Chats', 'Files', 'Memory'] as const).map((section) => (
                    <Button
                        key={section}
                        title={section === 'Chats' ? 'Conversations' : section}
                        active={tab === section}
                        press={() => setTab(section)}
                    >
                        <T kind="name" color={tab === section ? c.live : c.sub}>
                            {section}
                        </T>
                    </Button>
                ))}
                <Initiative openSource={openSource} bot={bot} request={request} />
            </>
        }>
            {tab !== 'Chats' ? (
                <BotRecords
                    configure={configure}
                    key={tab}
                    mode={tab}
                    request={request}
                    bot={bot}
                    person={person}
                    show={show}
                />
            ) : (
                <FlatList
                    key={history.length}
                    style={s.fill}
                    data={page?.chats ?? []}
                    keyExtractor={(t) => t.id}
                    contentContainerStyle={s.inset}
                    keyboardShouldPersistTaps="handled"
                    ListHeaderComponent={
                        <>
                            {paused && (
                                <View style={s.group}>
                                    <T kind="name">Bot paused</T>
                                    <T>
                                        {configure
                                            ? 'Resume this bot to start a new chat.'
                                            : 'Ask a space admin to resume this bot before starting a new chat.'}
                                    </T>
                                    {configure && (
                                        <Button title="Review availability" press={configure} />
                                    )}
                                </View>
                            )}
                            {(!paused || hasMain) && (
                                <Row
                                    face={<Face bot={bot} size={46} />}
                                    title="Main chat"
                                    detail={bot.purpose || bot.handle}
                                    press={open}
                                />
                            )}
                            <View
                                style={[
                                    s.row,
                                    { paddingVertical: 7, borderTopWidth: 1, borderColor: c.line },
                                ]}
                            >
                                <View style={s.fill}>
                                    <T kind="name">Side chats</T>
                                </View>
                                {!paused && <Button title="New" press={create} />}
                            </View>
                            {history.length > 1 && (
                                <Button
                                    title="Newer chats"
                                    press={() => setHistory(history.slice(0, -1))}
                                />
                            )}
                            {!!error && (
                                <Problem
                                    text={error}
                                    retry={!page ? () => setHistory([...history]) : undefined}
                                />
                            )}
                            {!page && !error && <Pending>Loading side chats…</Pending>}
                        </>
                    }
                    ListEmptyComponent={
                        page && !error ? (
                            <T kind="sub">
                                {history.length > 1 ? 'No older chats.' : 'No side chats yet.'}
                            </T>
                        ) : undefined
                    }
                    renderItem={({ item: t }) => (
                        <View style={s.row}>
                            <View style={s.fill}>
                                <Row
                                    title={label(t)}
                                    detail={new Date(t.lastActivityAt).toLocaleString()}
                                    tag={stateOf(t)}
                                    press={() => show(t)}
                                />
                            </View>
                            {removable(t) && (
                                <Button
                                    title={'Delete ' + label(t)}
                                    press={() => {
                                        setError('')
                                        ask(t)
                                    }}
                                >
                                    <Icon name="Trash" color={c.sub} size={20} />
                                </Button>
                            )}
                        </View>
                    )}
                    ListFooterComponent={
                        page?.older ? (
                            <Button
                                title="Older chats"
                                press={() => setHistory([...history, page.older])}
                            />
                        ) : undefined
                    }
                />
            )}
        </SectionPane>
    )
}
