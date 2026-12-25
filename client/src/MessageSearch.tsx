// The search over every conversation, in the place of the chats. The words live in the store, never in an address.
import React, { useEffect, useEffectEvent, useMemo, useRef, useState } from 'react'
import { FlatList, Keyboard, Platform, Text, View } from 'react-native'
import { useBackAction } from './bridge'
import { activityTime } from './chatIndex'
import type { Bot, Request, Thread } from './client'
import { recentKey, type ConversationSearch as Search, type SearchView } from './conversationSearch'
import { focusControl } from './Feedback'
import { keepEscape, speak, tooltip } from './findPlatform'
import { markedWords } from './knowledge'
import { Heading } from './KnowledgePieces'
import { bytes } from './project'
import type { RecentSearch } from './recentSearchHandlers'
import type { ProjectHit, SearchHit } from './search'
import { filterChips } from './searchFilters'
import { FilterChips, FilterPanel } from './SearchPanel'
import { recentRows, resultRows, searchState, type RecentRow, type ResultRow } from './searchResults'
import { cardLayout, layout, searchLayout, useTheme } from './theme'
import { Button, Face, Icon, Input, Problem, T, listKeys, ringRoom, s } from './ui'
import { mayTakeFocus } from './searchPlatform'
import { useSearchView, type SearchStore } from './useConversationSearch'
import { useRowFocus } from './useRowFocus'

type Props = {
    store: SearchStore
    request: Request
    bots: Bot[]
    threads: Thread[]
    wide: boolean
    /** What stands beside the button of a wide list, and what follows the field while nothing is searched. */
    heading?: React.ReactNode
    aside: React.ReactNode
    /** Someone asked for the search from the keyboard. */
    seeking: boolean
    sought: () => void
    openBot: (bot: Bot) => void
    show: (thread: Thread, focus?: string, words?: string) => void
    openProject: (project: ProjectHit, file?: string) => void
    /** The chats. */
    children: React.ReactNode
}
type Row = ResultRow | RecentRow
type Press = { nativeEvent: { key: string; altKey?: boolean; ctrlKey?: boolean; metaKey?: boolean; isComposing?: boolean }; preventDefault: () => void }
type Node = React.ComponentRef<typeof View>

export default function MessageSearch(props: Props) {
    const { store, request, bots, threads, wide, heading, aside, seeking, sought, openBot, show, openProject, children } = props
    const c = useTheme()
    const { search } = store
    const view = useSearchView(store)
    const field = useRef<React.ComponentRef<typeof Input>>(null)
    const whole = useRef<Node>(null)
    const filters = useRef<Node>(null)
    const wanted = useRef<'field' | 'opener'>(undefined)
    const leaving = useRef(false)
    const toEnd = useRef(false)
    const keeping = useRef<() => void>(undefined)
    const [typing, setTyping] = useState(false)
    const idle = view.phase === 'idle'
    const found = useMemo(() => idle ? [] : resultRows(view, bots, threads), [view, bots, threads, idle])
    const rows = useMemo<Row[]>(() => idle ? recentRows(view) : found, [idle, view, found])
    const stops = rows.filter(row => row.kind !== 'heading')
    const state = searchState(view, found)
    const { list, land, hold, drawn } = useRowFocus(rows)

    function toField() {
        if (field.current) field.current.focus()
        else wanted.current = 'field'
        search.open()
    }
    const takeSearch = useEffectEvent(() => {
        sought()
        toField()
    })
    useEffect(() => { if (seeking) takeSearch() }, [seeking])
    // A phone leaves the results for the conversation. Coming back starts at the row it left from.
    const comeBack = useEffectEvent(() => { if (!wide && !seeking && view.open && view.opened) land(view.opened) })
    useEffect(() => comeBack(), [])
    useEffect(() => { if (state.words) speak(state.words) }, [state.words])

    function close() {
        Keyboard.dismiss()
        wanted.current = wide ? 'opener' : undefined
        search.close()
        if (wide || Platform.OS !== 'web') return
        // The field opens the search when it takes the focus, but not now.
        leaving.current = true
        field.current?.focus()
        leaving.current = false
    }
    useBackAction(view.open, close)

    function keep(inside: boolean) {
        keeping.current?.()
        keeping.current = inside && view.open ? keepEscape() : undefined
    }
    useEffect(() => () => keeping.current?.(), [])

    function moveTo(at: number) {
        if (at < 0) field.current?.focus()
        else if (stops.length) land(stops[Math.min(at, stops.length - 1)].key)
    }
    function pressRow(event: Press, row: Row) {
        const { key, altKey, ctrlKey, metaKey } = event.nativeEvent
        if (altKey || ctrlKey || metaKey) return
        const at = stops.indexOf(row as typeof stops[number])
        if (key === 'ArrowDown') moveTo(at + 1)
        else if (key === 'ArrowUp') moveTo(at - 1)
        else if (key === 'Home') moveTo(0)
        else if (key === 'End') moveTo(stops.length - 1)
        else if (key === 'Delete' && row.kind === 'recent') remove(row.row)
        else if (key.length === 1 && key !== ' ') {
            search.type(view.query + key)
            field.current?.focus()
            toEnd.current = Platform.OS === 'windows'
        } else return
        event.preventDefault()
    }
    // Windows leaves the cursor before a letter that was typed on a row.
    useEffect(() => {
        if (!toEnd.current) return
        toEnd.current = false
        field.current?.setSelection(view.query.length, view.query.length)
    }, [view.query])
    function pressField(event: Press) {
        const { key, isComposing } = event.nativeEvent
        if (isComposing) return
        if (key === 'ArrowDown' && taken && stops.length) {
            event.preventDefault()
            moveTo(0)
        } else if (key === 'Enter' && Platform.OS === 'web') {
            // Left alone, the field would give up the focus.
            event.preventDefault()
            search.submit()
        } else if (key === 'Escape' && view.open) close()
    }
    function remove(row: RecentSearch) {
        const at = view.recent.indexOf(row)
        const next = view.recent[at + 1] ?? view.recent[at - 1]
        search.removeRecent(row)
        if (next) land(recentKey(next))
        else field.current?.focus()
    }
    /** The button that was pressed is gone. A phone would open its keyboard for the field. */
    function afterButton() {
        if (Platform.OS === 'web') field.current?.focus()
    }
    async function more(row: Extract<ResultRow, { kind: 'more' }>) {
        const load = {
            'more:projects': search.moreProjects, 'more:files': search.moreFiles, 'more:chat-files': search.moreChatFiles, 'more:messages': search.older,
            'more:recent': search.showAllRecents,
        }[row.key]
        const first = await load()
        // The button lost the focus while it waited.
        if (!mayTakeFocus(whole.current)) return
        if (first) land(first)
        else if (drawn(row.key)) land(row.key)
        else afterButton()
    }
    async function openMessage(hit: SearchHit) {
        Keyboard.dismiss()
        const place = await search.openMessage(hit)
        if (place) show(place.thread, place.message, place.words)
    }
    async function openChatFile(threadId: string, messageId: string) {
        Keyboard.dismiss()
        try {
            const thread = await request<Thread>('thread', { thread: threadId })
            show(thread, messageId, view.query)
        } catch {
            // The conversation is gone or no longer readable. The results stay.
        }
    }
    function choose(key: string, go: () => void) {
        Keyboard.dismiss()
        search.chose(key)
        go()
    }
    function draw(row: Row) {
        const ref = hold(row.key)
        if (row.kind === 'heading') return <View style={{ paddingTop: layout.inset, paddingHorizontal: layout.gap }}>
            <Heading level={2} kind="name">{row.title}</Heading></View>
        if (row.kind === 'recent') return <Recent row={row.row} hold={ref} search={() => {
            search.searchFor(row.row.query)
            afterButton()
        }} remove={() => remove(row.row)} />
        if (row.kind === 'more') {
            const again = !!row.problem && row.key !== 'more:recent'
            return (
                <View style={{ gap: layout.small }}>
                    {!!row.problem && <T color={c.error}>{row.problem}</T>}
                    <Button ref={ref} title={row.busy ? row.label : again ? 'Try again' : row.title} disabled={row.busy} style={s.listAction}
                        label={again ? 'Try again' : row.label} press={() => more(row)} />
                </View>
            )
        }
        if (row.kind === 'project') return <Line hold={ref} name={'Project ' + row.hit.name} title={row.hit.name} mark="Projects"
            press={() => choose(row.key, () => openProject(row.hit))} />
        if (row.kind === 'chat-file') {
            const { fileName, botName, threadId, messageId } = row.hit
            return <Line hold={ref} name={`${fileName} from ${botName}`} title={fileName}
                detail={botName} mark="File"
                press={() => choose(row.key, () => void openChatFile(threadId, messageId))} />
        }
        if (row.kind === 'file') {
            const { fileName, projectName, projectId, sizeBytes, fileId } = row.hit
            const size = bytes(sizeBytes)
            return <Line hold={ref} name={`${fileName} in project ${projectName}, ${size}`} title={fileName}
                detail={`${projectName}, ${size}`} mark="File"
                press={() => choose(row.key, () => openProject({ projectId, name: projectName }, fileId))} />
        }
        if (row.kind === 'message') return <Message row={row} hold={ref} busy={view.opening === row.key}
            problem={view.openProblem?.hit === row.hit ? view.openProblem.text : undefined} press={() => openMessage(row.hit)} />
        const { chat } = row
        return <Line hold={ref} name={[chat.title, chat.detail].filter(Boolean).join(', ')} title={chat.title} detail={chat.detail}
            face={!chat.thread?.isYours && <Face bot={chat.bot} size={c.desktop?.portrait ?? layout.portrait} />}
            press={() => choose(row.key, () => {
                if (chat.thread) show(chat.thread)
                else if (chat.bot) openBot(chat.bot)
            })} />
    }

    const taken = view.open && (!idle || view.panel || !!rows.length || !!view.recentProblem || !!filterChips(view.filters).length)
    return (
        <View ref={whole} onFocus={() => keep(true)} onBlur={() => keep(false)} style={[s.fill, { gap: layout.small }]} {...(Platform.OS === 'web' ? {
            // A list that floats over the search closes on its own Escape.
            onKeyDown: (event: Press) => {
                const { currentTarget, target } = event as unknown as { currentTarget: { contains: (node: unknown) => boolean }; target: unknown }
                const inside = currentTarget.contains(target)
                if (event.nativeEvent.key === 'Escape' && !event.nativeEvent.isComposing && view.open && inside) close()
            },
        } : Platform.OS === 'windows' ? {
            onKeyDown: (event: Press) => { if (event.nativeEvent.key === 'Escape' && view.open) close() },
        } : {})}>
            <View style={[s.row, { gap: layout.small, flexWrap: 'wrap' }]}>
                {wide && !view.open ? <>
                    <View style={s.fill}>{heading}</View>
                    <Button title="Search messages" press={toField} ref={node => {
                        if (!node || wanted.current !== 'opener') return
                        wanted.current = undefined
                        focusControl(node)
                    }}><Icon name="Search" color={c.sub} /></Button>
                </> : (
                    <View style={[s.row, { flexGrow: 1, flexShrink: 1, flexBasis: searchLayout.field, minWidth: 0, gap: layout.small,
                        // The Windows field is square and would cover the rounded edge.
                        paddingLeft: layout.inset, paddingRight: Platform.OS === 'windows' ? layout.inset : 0, backgroundColor: c.card, borderRadius: layout.control, borderWidth: layout.line, borderColor: c.edge },
                        typing && { outlineStyle: 'solid', outlineWidth: cardLayout.focus, outlineColor: c.sub }]}>
                        <Icon name="Search" color={c.sub} />
                        <Input
                            ref={node => {
                                field.current = node
                                if (!node || wanted.current !== 'field') return
                                wanted.current = undefined
                                node.focus()
                            }}
                            label="Search messages"
                            // The frame around it shows the focus.
                            style={{ flex: 1, borderWidth: 0, outlineColor: 'transparent', paddingHorizontal: layout.small }}
                            value={view.query}
                            onChangeText={search.type}
                            onFocus={() => {
                                setTyping(true)
                                if (!leaving.current) search.open()
                            }}
                            onBlur={() => setTyping(false)}
                            returnKeyType="search"
                            submitBehavior="submit"
                            onSubmitEditing={() => {
                                Keyboard.dismiss()
                                search.submit()
                            }}
                            onKeyPress={pressField}
                            {...(Platform.OS === 'windows' ? {
                                onKeyDown: pressField, keyDownEvents: view.open ? [{ code: 'ArrowDown' }, { code: 'Escape' }] : [],
                            } : {})}
                        />
                        {/* Tab goes from the words to the filters. Escape closes the search from the keyboard. */}
                        {view.open && <Button title="Close search" icon="×" press={close} tabIndex={-1}
                            ref={node => tooltip(node, 'Close search')} />}
                    </View>
                )}
                {view.open ? <Button ref={filters} title="Filters" expanded={view.panel} press={() => search.showFilters(!view.panel)} /> : aside}
            </View>
            {!taken ? children : (
                <FlatList {...list} style={ringRoom?.list} data={rows} keyExtractor={row => row.key} keyboardShouldPersistTaps="handled"
                    contentContainerStyle={{ gap: layout.small, paddingBottom: layout.gap, ...ringRoom?.content }}
                    ListHeaderComponent={
                        <View style={{ gap: layout.inset, paddingTop: layout.gap }}>
                            {view.panel && <FilterPanel filters={view.filters} change={search.filter} {...{ bots, request }} />}
                            <FilterChips filters={view.filters} change={search.filter} removed={() => focusControl(filters.current)} />
                            <Status {...{ state, view, search }} again={afterButton} />
                            {idle && <RecentHead view={view} clear={() => {
                                search.clearRecents()
                                afterButton()
                            }} />}
                        </View>
                    }
                    renderItem={({ item }) => (
                        <View {...((Platform.OS === 'web' || Platform.OS === 'windows') && item.kind !== 'heading' ? {
                            onKeyDown: (event: Press) => pressRow(event, item),
                            ...(Platform.OS === 'windows' ? { keyDownEvents: listKeys } : {}),
                        } : {})}>
                            {draw(item)}
                        </View>
                    )} />
            )}
        </View>
    )
}

/** How the search stands, in one sentence, and the one thing to do about it. */
function Status({ state, view, search, again }: {
    state: ReturnType<typeof searchState>
    view: SearchView
    search: Search
    again: () => void
}) {
    const action = state.kind === 'nothing' ? { title: 'Clear the search', run: search.clearWords }
        : state.kind === 'filtered' ? { title: 'Clear filters', run: search.clearFilters }
        : state.kind === 'failed' && view.problem?.again ? { title: 'Try again', run: search.retry } : undefined
    return (
        <View style={{ gap: layout.small }}>
            {/* It is always there, so that a screen reader hears each new sentence. */}
            <View accessibilityLiveRegion="polite" style={{ paddingHorizontal: layout.gap }}>
                {!!state.words && <T kind={state.kind === 'searching' || state.kind === 'found' ? 'sub' : 'body'}>{state.words}</T>}
            </View>
            {action && <Button title={action.title} style={s.listAction} press={() => {
                action.run()
                again()
            }} />}
        </View>
    )
}

function RecentHead({ view, clear }: { view: SearchView; clear: () => void }) {
    return <>
        {view.recentProblem && <Problem {...view.recentProblem} />}
        {!!view.recent.length && <View style={[s.row, { flexWrap: 'wrap', paddingHorizontal: layout.gap }]}>
            <View style={{ flexGrow: 1 }}><Heading level={2} kind="name">Recent searches</Heading></View>
            <Button title="Clear recent searches" label="Clear all" press={clear} />
        </View>}
    </>
}

function Recent({ row, hold, search, remove }: {
    row: RecentSearch; hold: (node: Node | null) => void; search: () => void; remove: () => void
}) {
    const name = 'Remove ' + row.query
    return (
        <View style={[s.row, { gap: 0 }]}>
            <Button ref={hold} title={'Search for ' + row.query} press={search}
                style={{ flex: 1, minWidth: 0, alignItems: 'flex-start', paddingHorizontal: layout.gap }}><T one>{row.query}</T></Button>
            <Button title={name} icon="×" press={remove} ref={node => tooltip(node, name)} />
        </View>
    )
}

const lineStyle = [s.row, { justifyContent: 'flex-start' as const, paddingHorizontal: layout.gap, paddingVertical: layout.gap }]

function Line({ hold, name, title, detail, mark, face, press }: {
    hold: (node: Node | null) => void
    name: string
    title: string
    detail?: string
    mark?: React.ComponentProps<typeof Icon>['name']
    face?: React.ReactNode
    press: () => void
}) {
    const c = useTheme()
    return (
        <Button ref={hold} title={name} press={press} style={lineStyle}>
            {mark ? <Icon name={mark} color={c.sub} /> : face}
            <View style={s.fill}>
                <T kind="name" one>{title}</T>
                {!!detail && <T kind="sub" one>{detail}</T>}
            </View>
        </Button>
    )
}

function Message({ row, hold, busy, problem, press }: {
    row: Extract<ResultRow, { kind: 'message' }>
    hold: (node: Node | null) => void
    busy: boolean
    problem?: string
    press: () => void
}) {
    const c = useTheme()
    const { hit, heading, place, found } = row
    const when = activityTime(hit.sentAt, new Date())
    return <>
        <Button ref={hold} title={`${heading} in ${place}, ${when}: ${found.text}`} press={press}
            style={{ alignItems: 'stretch', paddingHorizontal: layout.gap, paddingVertical: layout.gap, gap: layout.tiny }}>
            <T kind="name" one>{heading}</T>
            <T kind="sub" one>{busy ? 'Opening the conversation.' : `${place}, ${when}`}</T>
            <T lines={3}>{markedWords({ snippet: found.text, matches: found.matches }).map((part, at) =>
                <Text key={at} style={part.found && { fontWeight: '700', color: c.ink }}>{part.text}</Text>)}</T>
        </Button>
        {!!problem && <Problem text={'DroverHand could not open that conversation. ' + problem} retry={press} />}
    </>
}
