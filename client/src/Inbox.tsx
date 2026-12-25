import React, { useMemo, useState } from 'react'
import { FlatList, Keyboard, View } from 'react-native'
import type { Bot, Thread, Request } from './client'
import { Button, Face, Icon, T, ringRoom, s } from './ui'
import { activityTime, chatSections, inbox } from './chatIndex'
import Runs from './Runs'
import { crewTree } from './crewTree'
import { layout, useTheme } from './theme'
import MessageSearch from './MessageSearch'
import type { ProjectHit } from './search'
import type { SearchStore } from './useConversationSearch'

type Props = {
    spaceId: string
    start: () => void
    preview?: string
    role: string
    bots: Bot[]
    threads: Thread[]
    current?: Thread
    request: Request
    open: (b: Bot) => void
    /** Opens a conversation, at a message when given, and with find open on `words` when given. */
    show: (t: Thread, focus?: string, words?: string) => void
    loading: boolean
    wide: boolean
    /** Someone asked for chat search from the keyboard. */
    seeking: boolean
    sought: () => void
    search: SearchStore
    openProject: (project: ProjectHit, file?: string) => void
}
export default function Inbox(props: Props) {
    const { preview, role, bots, threads, current, request, open, show, loading, wide, seeking, sought, search, openProject } = props
    const c = useTheme(),
        [journal, showRuns] = useState(false)
    const start = <Button title="New chat" mark="Plus" press={props.start}
        style={[s.listAction, wide && { paddingHorizontal: layout.small }]} />
    const rows = useMemo(() => chatSections(inbox(bots, threads, ''), crewTree(bots)), [bots, threads])
    return (
        <>
            {journal && (
                <Runs spaceId={props.spaceId} key={role} {...{ request, show, bots, role }} close={() => showRuns(false)} />
            )}
            <MessageSearch
                store={search}
                heading={wide && start}
                {...{ request, bots, threads, wide, seeking, sought, show, openProject }}
                openBot={open}
                aside={
                    <Button
                        title="Runs"
                        press={() => {
                            Keyboard.dismiss()
                            showRuns(true)
                        }}
                    />
                }
            >
                <FlatList
                    style={ringRoom?.list}
                    ListHeaderComponent={wide ? undefined : start}
                    data={rows}
                    keyExtractor={(v) => v.id}
                    keyboardShouldPersistTaps="handled"
                    contentContainerStyle={{ gap: 3, paddingBottom: 8, ...ringRoom?.content }}
                    renderItem={({ item: r }) => {
                        const active = !!current && current.id === r.thread?.id
                        const secondary = r.detailText
                        const roleColor = r.thread?.attention?.failed ? c.error
                            : r.thread?.attention?.waitingForYou ? c.warning : c.live
                        const time = r.thread && activityTime(r.thread.lastActivityAt, new Date())
                        const excerpt = active && !r.thread?.isYours ? preview : undefined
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
                                                minHeight: layout.row, borderRadius: layout.card,
                                            },
                                        ]}
                                        press={() => {
                                            Keyboard.dismiss()
                                            if (r.thread) show(r.thread)
                                            else if (r.bot) open(r.bot)
                                        }}
                                    >
                                        {!r.thread?.isYours && <Face
                                            bot={r.bot}
                                            pose={
                                                r.thread?.attention?.waitingForYou
                                                    ? 'Waiting'
                                                    : r.thread?.attention?.failed
                                                      ? 'Failed'
                                                      : undefined
                                            }
                                            size={c.desktop?.portrait ?? layout.portrait}
                                        />}
                                        <View style={{ flex: 1, gap: 3 }}>
                                            <View style={s.row}>
                                                <View style={s.fill}><T kind="name" one>{r.title}</T></View>
                                                {!!time && <View style={{ maxWidth: '44%' }}>
                                                    <T kind="sub" one color={c.caption}>{time}</T>
                                                </View>}
                                            </View>
                                            {!!(excerpt || secondary) && (
                                                <T kind="sub" one>{excerpt || secondary}</T>
                                            )}
                                            {!!r.statusText && (
                                                <T kind="sub" color={roleColor}>
                                                    {r.statusText}
                                                </T>
                                            )}
                                        </View>
                                        {!wide && !r.thread && <Icon name="Next" color={c.sub} />}
                                    </Button>
                                </View>
                            </View>
                        )
                    }}
                    ListEmptyComponent={
                        !loading ? (
                            <T kind="sub">No conversations yet.</T>
                        ) : undefined
                    }
                />
            </MessageSearch>
        </>
    )
}
