import React, { useMemo, useState } from 'react'
import { FlatList, Keyboard, Platform, useWindowDimensions, View } from 'react-native'
import type { Bot, Thread, Request } from './client'
import { Button, Face, Icon, T, ringRoom, s } from './ui'
import { activityTime, chatList, chatStatus, inbox, type ChatRow, type PinnedChat } from './chatIndex'
import { CrewDialog } from './CrewActions'
import { mayTakeFocus } from './searchPlatform'
import { useRowFocus } from './useRowFocus'
import Runs from './Runs'
import { crewTree } from './crewTree'
import { layout, useTheme } from './theme'
import MessageSearch from './MessageSearch'
import type { ProjectHit } from './search'
import type { SearchStore } from './useConversationSearch'

type Props = {
    changePin: (bot: Bot) => void
    savingPin: boolean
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
    const { pins, rows } = useMemo(() => chatList(inbox(bots, threads, ''), crewTree(bots)), [bots, threads])
    const [chosen, choose] = useState<{ id: string; keyboard: boolean }>()
    const target = chosen && bots.find(bot => bot.id === chosen.id)
    const { list, hold: register, land } = useRowFocus(rows)
    const returnTo = React.useRef<string>(undefined)
    React.useLayoutEffect(() => {
        const id = returnTo.current
        if (!id || props.savingPin) return
        returnTo.current = undefined
        if (!mayTakeFocus(null)) return
        const row = pins.find(item => item.bot.id === id)
            ?? rows.find(item => item.bot?.id === id && (!item.thread || item.thread.isMain))
        if (row) land(row.id)
    }, [props.savingPin, pins, rows, land])
    const focusedPin = React.useRef<string>(undefined)
    const sizes = React.useRef({ list: 0, header: 0 })
    const [fixed, setFixed] = useState(true)
    function measure(part: 'list' | 'header', height: number) {
        sizes.current[part] = height
        const room = sizes.current
        if (!room.list || !room.header) return
        // Moving the header into or out of the scrolling list remounts the focused tile.
        const fits = room.list >= room.header + layout.row + layout.small
        if (fits !== fixed && focusedPin.current) returnTo.current = focusedPin.current
        setFixed(fits)
    }
    function visit(row: ChatRow) {
        Keyboard.dismiss()
        if (row.thread) show(row.thread)
        else if (row.bot) open(row.bot)
    }
    const header = pins.length ? <View onLayout={e => measure('header', e.nativeEvent.layout.height)}>
        {!wide && start}
        <PinnedBots {...{ pins, current, visit, choose, register, focusedPin }} />
    </View> : undefined
    return (
        <>
            {target && <CrewDialog title={target.name} close={() => choose(undefined)}>
                <Button title={target.pinnedAt ? 'Unpin bot' : 'Pin bot'} disabled={props.savingPin}
                    mark={target.pinnedAt ? 'Close' : 'Plus'} press={() => {
                        if (chosen?.keyboard) returnTo.current = target.id
                        choose(undefined)
                        props.changePin(target)
                    }} />
            </CrewDialog>}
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
                <View style={s.fill} onLayout={e => measure('list', e.nativeEvent.layout.height)}>
                    {fixed && header}
                    <FlatList
                        {...list}
                        style={ringRoom?.list}
                        ListHeaderComponent={header ? (fixed ? undefined : header) : wide ? undefined : start}
                        data={rows}
                        keyExtractor={(v) => v.id}
                        keyboardShouldPersistTaps="handled"
                        contentContainerStyle={{ gap: 3, paddingBottom: 8, ...ringRoom?.content }}
                        renderItem={({ item: r }) => {
                            const bot = (!r.thread || r.thread.isMain) && r.bot
                            const hold = bot ? (keyboard = false) => choose({ id: bot.id, keyboard }) : undefined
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
                                    <View style={line} {...pinShortcut(hold)}>
                                        <Button
                                            ref={bot ? register(r.id) : undefined}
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
                                            hold={hold && (() => hold())}
                                            press={() => visit(r)}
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
                            !loading && !pins.length ? (
                                <T kind="sub">No conversations yet.</T>
                            ) : undefined
                        }
                    />
                </View>
            </MessageSearch>
        </>
    )
}

function pinShortcut(hold?: (keyboard?: boolean) => void) {
    if (!hold || (Platform.OS !== 'web' && Platform.OS !== 'windows')) return {}
    return {
        onContextMenu(event: { preventDefault(): void }) {
            event.preventDefault()
            hold()
        },
        onAuxClick(event: { nativeEvent: { button: number } }) {
            if (Platform.OS === 'windows' && event.nativeEvent.button === 2) hold()
        },
        onKeyDown(event: { nativeEvent: { key: string; shiftKey?: boolean }; preventDefault(): void }) {
            if (event.nativeEvent.shiftKey && event.nativeEvent.key === 'F10') {
                event.preventDefault()
                hold(true)
            }
        },
    }
}

function PinnedBots({ pins, current, visit, choose, register, focusedPin }: {
    pins: PinnedChat[]
    current?: Thread
    visit: (row: ChatRow) => void
    choose: (target: { id: string; keyboard: boolean }) => void
    focusedPin: React.RefObject<string | undefined>
    register: (id: string) => React.Ref<React.ComponentRef<typeof View>>
}) {
    const c = useTheme()
    const { fontScale } = useWindowDimensions()
    const slot = layout.row * Math.max(1, (c.desktop?.typeScale ?? 1) * fontScale)
    function tile(row: PinnedChat) {
        const status = chatStatus(row)
        const pose = row.thread?.attention?.waitingForYou ? 'Waiting' : row.thread?.attention?.failed ? 'Failed' : undefined
        const hold = (keyboard = false) => choose({ id: row.bot.id, keyboard })
        return (
            <View key={row.bot.id} style={{ flexBasis: slot, flexGrow: 1, maxWidth: '100%' }}
                onFocus={() => { focusedPin.current = row.bot.id }}
                onBlur={() => { focusedPin.current = undefined }}
                {...pinShortcut(hold)}>
                <Button ref={register(row.id)} title={['Pinned', row.title, status].filter(Boolean).join(', ')}
                    active={!!current && current.id === row.thread?.id} hold={() => hold()}
                    style={{ gap: layout.small, padding: layout.small }} press={() => visit(row)}>
                    <Face bot={row.bot} pose={pose} size={c.desktop?.target ?? layout.target} />
                    <View style={{ width: '100%' }}>
                        <T center kind="sub" color={c.ink} lines={2}>{row.title}</T>
                        {!!status && <T center kind="sub" color={pose === 'Waiting' ? c.warning : pose === 'Failed' ? c.error : c.live}>{status}</T>}
                    </View>
                </Button>
            </View>
        )
    }
    return (
        <View style={{ borderBottomColor: c.line, borderBottomWidth: layout.line, paddingBottom: layout.gap }}>
            <View style={{ paddingLeft: layout.gap, paddingVertical: layout.small }}>
                <T kind="sub">Pinned</T>
            </View>
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', rowGap: layout.small }}>
                {pins.map(tile)}
            </View>
        </View>
    )
}
