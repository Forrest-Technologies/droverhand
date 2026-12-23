import { Pending } from './Feedback'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { FlatList, Keyboard, Platform, View } from 'react-native'
import { failure, type Bot, type Thread, type Request } from './client'
import { Button, Face, Icon, Input, Problem, Row, T, s } from './ui'
import { activityTime, chatSections, inbox, type Results, type Hit, type Cursor } from './chatIndex'
import Runs from './Runs'
import { crewTree } from './crewTree'
import { useTheme } from './theme'

type Props = {
    role: string
    bots: Bot[]
    threads: Thread[]
    current?: Thread
    request: Request
    open: (b: Bot) => void
    show: (t: Thread, focus?: string) => void
    loading: boolean
    wide: boolean
}
export default function Inbox({ role, bots, threads, current, request, open, show, loading, wide }: Props) {
    const c = useTheme(),
        [journal, showRuns] = useState(false)
    const [query, setQuery] = useState(''),
        [result, setResult] = useState<Results>()
    const [busy, setBusy] = useState(false),
        [error, setError] = useState(''),
        [mine, setMine] = useState(false)
    const serial = useRef(0),
        cursors = useRef<(Cursor | undefined)[]>([])
    const tree = useMemo(() => crewTree(bots), [bots])
    const rows = useMemo(
        () => chatSections(inbox(bots, threads, query), tree, !!query.trim()),
        [bots, threads, query, tree],
    )
    function clear(text: string) {
        serial.current++
        setQuery(text)
        setBusy(false)
        setResult(undefined)
        setError('')
        cursors.current = []
    }
    useEffect(
        () => () => {
            serial.current++
        },
        [],
    )
    async function search(next: (Cursor | undefined)[] = [undefined], own = mine) {
        if (!query.trim()) return
        Keyboard.dismiss()
        const key = ++serial.current
        setError('')
        setBusy(true)
        try {
            const page = await request<Results>('search', {
                query: query.trim(),
                mine: own,
                before: next.at(-1),
            })
            if (key === serial.current) {
                setResult(page)
                setMine(own)
                cursors.current = next
            }
        } catch (e) {
            if (key === serial.current) setError(failure(e))
        } finally {
            if (key === serial.current) setBusy(false)
        }
    }
    async function jump(hit: Hit) {
        const key = ++serial.current
        setBusy(true)
        try {
            const summary = await request<Thread>('thread', { thread: hit.threadId })
            if (key === serial.current) show(summary, hit.messageId)
        } catch (e) {
            if (key === serial.current) setError(failure(e))
        } finally {
            if (key === serial.current) setBusy(false)
        }
    }
    return (
        <>
            <View style={[s.row, { gap: 3 }]}>
                <View
                    style={[
                        s.row,
                        {
                            flex: 1,
                            minWidth: 0,
                            paddingLeft: 13,
                            // The Windows field is square and would cover the rounded edge.
                            paddingRight: Platform.OS === 'windows' ? 13 : 0,
                            gap: 5,
                            backgroundColor: c.card,
                            borderRadius: 15,
                            borderWidth: 1,
                            borderColor: c.edge,
                        },
                    ]}
                >
                    <Icon name="Search" color={c.sub} size={19} />
                    <Input
                        label="Search chats"
                        style={{
                            flex: 1,
                            minWidth: 0,
                            borderWidth: 0,
                            paddingHorizontal: 4,
                            minHeight: 46,
                        }}
                        value={query}
                        onChangeText={clear}
                        clearButtonMode="while-editing"
                        returnKeyType="search"
                        onSubmitEditing={() => search()}
                    />
                </View>
                {journal && (
                    <Runs key={role} {...{ request, show, bots, role }} close={() => showRuns(false)} />
                )}
                {!query.trim() && (
                    <Button
                        title="Runs"
                        press={() => {
                            Keyboard.dismiss()
                            showRuns(true)
                        }}
                    />
                )}
                {!!query.trim() && (
                    <Button title="Search messages" press={() => search()} disabled={busy}>
                        <Icon name="Search" color={c.live} />
                    </Button>
                )}
            </View>
            {busy && <Pending>Searching messages…</Pending>}
            {!!error && <Problem text={error} retry={() => search()} />}
            {result ? (
                <>
                    <View style={[s.row, { flexWrap: 'wrap', gap: 2 }]}>
                        <Button
                            title="All chats"
                            active={!mine}
                            disabled={busy}
                            press={() => search([undefined], false)}
                        />
                        <Button
                            title="My chats"
                            active={mine}
                            disabled={busy}
                            press={() => search([undefined], true)}
                        />
                    </View>
                    <FlatList
                        data={result.hits}
                        key={result.hits[0]?.messageId}
                        keyExtractor={(h) => h.messageId}
                        keyboardShouldPersistTaps="handled"
                        ListEmptyComponent={<T kind="sub">No matching messages.</T>}
                        ListHeaderComponent={
                            cursors.current.length > 1 ? (
                                <Button
                                    title="Newer results"
                                    press={() => search(cursors.current.slice(0, -1))}
                                />
                            ) : undefined
                        }
                        renderItem={({ item: h }) => (
                            <Button
                                disabled={busy}
                                title={
                                    'Open match in ' + (h.threadTitle || h.botName) + ', ' + h.snippet
                                }
                                style={{ alignItems: 'stretch', paddingVertical: 12, gap: 4 }}
                                press={() => jump(h)}
                            >
                                <T kind="name" one>
                                    {h.inMainConversation ? h.botName : h.threadTitle || 'Side chat'}
                                </T>
                                <T kind="sub" one>
                                    {h.fromBot ? 'Bot reply' : 'You'}
                                </T>
                                <T>{h.snippet}</T>
                            </Button>
                        )}
                        ListFooterComponent={
                            result.older ? (
                                <Button
                                    title="Older results"
                                    disabled={busy}
                                    press={() => search([...cursors.current, result.older])}
                                />
                            ) : undefined
                        }
                    />
                </>
            ) : (
                <FlatList
                    data={rows}
                    keyExtractor={(v) => v.id}
                    keyboardShouldPersistTaps="handled"
                    contentContainerStyle={{ gap: 3, paddingBottom: 8 }}
                    renderItem={({ item: r }) => {
                        const active = !!current && current.id === r.thread?.id
                        const moving = !!r.thread?.activeRunId && !r.thread?.attention?.waitingForYou
                        const secondary = r.detailText
                        const roleColor = r.thread?.attention?.failed ? c.error : c.live
                        const inset = Math.min(3, r.depth) * (wide ? 8 : 14)
                        const line = {
                            borderBottomWidth: wide ? 0 : 1,
                            borderBottomColor: c.line,
                            marginLeft: inset,
                        }
                        return (
                            <View>
                                {r.heading && (
                                    <View
                                        style={{
                                            paddingHorizontal: wide ? 10 : 8,
                                            paddingTop: 14,
                                            paddingBottom: 5,
                                        }}
                                    >
                                        <T kind="sub">{r.heading}</T>
                                    </View>
                                )}
                                <View style={line}>
                                    <Button
                                        title={[r.title, secondary, r.statusText]
                                            .filter(Boolean)
                                            .join(', ')}
                                        active={active}
                                        style={[
                                            s.item,
                                            {
                                                paddingHorizontal: wide ? 8 : 7,
                                                gap: wide ? 10 : 13,
                                                minHeight: wide ? 62 : 76,
                                            },
                                        ]}
                                        press={() => {
                                            Keyboard.dismiss()
                                            if (r.thread) show(r.thread)
                                            else if (r.bot) open(r.bot)
                                        }}
                                    >
                                        <Face
                                            bot={r.bot}
                                            working={moving}
                                            pose={
                                                r.thread?.attention?.waitingForYou
                                                    ? 'Waiting'
                                                    : r.thread?.attention?.failed
                                                      ? 'Failed'
                                                      : undefined
                                            }
                                            size={wide ? c.desktop?.portrait ?? 42 : 52}
                                        />
                                        <View style={{ flex: 1, gap: 3 }}>
                                            <T kind="name" one>
                                                {r.title}
                                            </T>
                                            {!!secondary && (
                                                <T kind="sub" one>
                                                    {secondary}
                                                </T>
                                            )}
                                            {!!r.statusText && (
                                                <T kind="sub" color={roleColor}>
                                                    {r.statusText}
                                                </T>
                                            )}
                                        </View>
                                        {!wide &&
                                            (r.thread ? (
                                                <T kind="sub">
                                                    {activityTime(r.thread.lastActivityAt, new Date())}
                                                </T>
                                            ) : (
                                                <T color={c.sub}>›</T>
                                            ))}
                                    </Button>
                                </View>
                            </View>
                        )
                    }}
                    ListEmptyComponent={
                        !loading ? (
                            <T kind="sub">
                                {query
                                    ? 'No matching chat titles. Search messages to look inside chats.'
                                    : 'No bots in this space.'}
                            </T>
                        ) : undefined
                    }
                />
            )}
        </>
    )
}
