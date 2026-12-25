import { dayHeading } from './timestamp'
import { TimestampLabel } from './TimestampLabel'
import { ApprovalDetails } from './ApprovalDetails'
import { focusControl, Pending, Recovery } from './Feedback'
import React, { useEffect, useRef, useState } from 'react'
import { ActivityIndicator, AppState, Platform, FlatList, View, useWindowDimensions } from 'react-native'
import {
    nextSubscription,
    type Reaction,
    failure,
    label,
    type Activity,
    type Bot,
    type History,
    type Message,
    type Request,
    type Thread,
} from './client'
import type { CellRendererProps } from '@react-native/virtualized-lists'
import {
    replyRest,
    anchorAt,
    restoreAnchor,
    type LineBox,
    typingLayout,
    isNearEnd,
    remember,
    canRestore,
    refreshOnReturn,
    type ReadingPosition,
} from './reading'
import { actionName, alternative, lineGesture, sendGesture, readingStyle, type ChatPreferences } from './typing'
import { cardLayout, layout, useTheme } from './theme'
import { ordered, recover } from './outbox'
import ShareFile from './ShareFile'
import FilePreview from './FilePreview'
import type { StoredFile } from './client'
import AgentCardView from './AgentCard'
import type { AgentCard, CardAnswer } from './agentCards'
import type { FindRequest } from './conversationFind'
import { DelegatedWork, Delegation, type WorkSelection } from './Delegation'
import FindBar from './FindBar'
import { aim, land, rowOffset, type LandingHost } from './findLanding'
import { FoundIn, FoundWords } from './findMarks'
import { holdFocus, measureMatch, measureRow, watchEscape, type MatchPlace } from './findPlatform'
import type { FindShortcuts } from './findShortcuts'
import { filePart, toolPart } from './findText'
import { joinPage, refreshCursor, rowAfter, type HistoryCursor } from './historyWindow'
import { answerState } from './richHistory'
import { workOutcome } from './delegatedProgress'
import Reply from './Reply'
import Copy from './Copy'
import { messagePreview, toolGroups } from './messageReading'
import ReplyLinks from './ReplyLinks'
import { createSeek } from './seek'
import DreamLine, { DreamsUnread } from './DreamLine'
import SkillFixLine, { FixesUnread } from './SkillFixLine'
import SkillProposal, { AnsweredSkill } from './SkillProposal'
import ConnectCard from './ConnectCard'
import ProposeCard from './ProposeCard'
import { readProposal } from './proposal'
import { placeFixes, proposesSkill, type SkillFix } from './skillProposals'
import { useConversationFind } from './useConversationFind'
import { useDreams } from './useDreams'
import { useSkillFixes } from './useSkillFixes'
import { MessageActions, MessageRow } from './MessageRow'
import MessagePanel from './MessagePanel'
import {
    canCopy,
    quoteDraft,
    quoteTarget,
    reactions,
    undoOffer,
    type UndoTurn,
    type Removed,
} from './messageActions'
import Options from './Options'
import { RecordingBar, SpeechButton, useChatSpeech } from './SpeechBar'
import { appendTranscript } from './speechControls'
import ContextMeter, { useContextMeter } from './ContextMeter'
import ConversationCall from './ConversationCall'
import { Outreach, SuggestedRule } from './ConversationCard'
import {
    applyDecision,
    decide,
    decisionFailure,
    outreachFor,
    refreshDecisions,
    suggestionFor,
    type Decision,
} from './conversationDecisions'
import { composerKeys } from './composerKeys'
import { linux } from './hostPlatform'
import { composerReturn, composerTransfers, revealComposerCaret, useBackAction } from './bridge'
import ComposerSkills, { skillListId, skillOptionId } from './ComposerSkills'
import {
    choices,
    choose,
    closeList,
    emptyDraft,
    moveCaret,
    putBack,
    replaceText,
    standing,
    typeText,
    type Draft,
} from './composerReferences'
import type { BotSkill, BotSkills } from './skills'
import LookupCard, { type LookupLinks } from './LookupCard'
import { previewOf, canSend, decode, empty, encode, type Attachment, type Parts } from './parts'
import { Button, Face, Icon, Input, Problem, T, s } from './ui'

const scrollKeys = ['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End', ' ']
type MessageContextEvent = {
    target?: {
        closest(query: string): unknown
        ownerDocument?: { getSelection?(): unknown }
    }
    preventDefault(): void
}

type UnconfirmedSend = {
    text: string
    parts: Parts
    previous: Set<string>
    match?: boolean
}

/** Browsers add no line for Ctrl or Cmd + Enter. This way keeps the caret and undo, and reports the change. */
function startLine() {
    const page = globalThis as unknown as { document: { execCommand(name: string, dialog: boolean, value: string): boolean } }
    page.document.execCommand('insertText', false, '\n')
}

function shown(m: Message) {
    return (
        m.cards?.length || m.handoffs?.length || m.lookups?.length || m.text || m.links?.length || m.quote ||
        m.files.length || m.tools.length || m.role === 'user' || outreachFor(m) || m.skillAnswers?.length
    )
}

// Marks the message that holds the current match, as a place and not as a state.
function Ring() {
    const c = useTheme()
    return <View pointerEvents="none" testID="find-ring" style={{
        position: 'absolute', top: -layout.small, right: -layout.gap, bottom: -layout.small, left: -layout.gap,
        borderWidth: cardLayout.focus, borderColor: c.sub, borderRadius: layout.card,
    }} />
}

// History has no client request id. A new matching row warrants a review, never automatic deletion.
function appearedInHistory(sent: UnconfirmedSend, rows: Message[]) {
    return rows.some(row =>
        row.role === 'user' && row.owned && !sent.previous.has(row.id) &&
        row.text === sent.text && row.quote?.id === sent.parts.quote?.id &&
        row.files.length === sent.parts.files.length &&
        row.files.every((file, index) => file.id === sent.parts.files[index].id),
    )
}

type Props = {
    starter?: { computer: boolean }
    previewText: (preview: { id: string; text: string } | undefined) => void
    delivery?: import('./ShareReview').DraftDelivery
    reloadBots: () => void
    prefs: ChatPreferences
    change: { history: boolean; reactions: string[] }
    forked: (thread: Thread) => void
    places: Map<string, ReadingPosition>
    scope: string
    thread: Thread
    focus?: string
    bot?: Bot
    bots: Bot[]
    request: Request
    back: () => void
    botMenu: React.ReactNode
    updated: (t: Thread) => void
    openSkill: (id?: string) => void
    openPage: LookupLinks['openPage']
    openMessage: LookupLinks['openMessage']
    shortcuts: FindShortcuts
    /** A search result's words and message, to open find on. */
    wanted?: FindRequest
    /** The request has been taken, so coming back later doesn't open find again. */
    took: () => void
    /** Where the bot's memory is set up, for the link beside what fills its context. */
    memory?: { title: string; open: () => void }
    manage?: boolean
}
export default function Chat({
    starter,
    previewText,
    delivery,
    reloadBots,
    prefs,
    change,
    forked,
    places,
    scope,
    thread,
    focus,
    bot,
    bots,
    request,
    back,
    botMenu,
    updated,
    openSkill,
    openPage,
    openMessage,
    shortcuts,
    wanted,
    took,
    memory,
    manage = false,
}: Props) {
    const c = useTheme(),
        { width, fontScale } = useWindowDimensions()
    const { busy: preferred, scrolling: reading } = prefs
    const desktop = c.desktop
    const [editing, editFocus] = useState(false)
    const quiet = c.quiet && prefs.layout === 'Theme'
    const { document, maxWidth } = readingStyle(prefs, c.document, desktop)
    const measure = !c.quiet && desktop && c.type && prefs.width === 'Standard'
        ? Math.round(c.type.measure * c.type.reading.fontSize * 0.62) : undefined
    const [viewport, setViewport] = useState({ width: 0, height: 0 })
    const [messages, setMessages] = useState<Message[]>([]),
        [run, setRun] = useState(thread.activeRunId),
        [activity, setActivity] = useState<Activity>()
    const attaching = useRef(false)
    const [fileError, fileProblem] = useState(''),
        [percent, progress] = useState<number>()
    const [parts, setParts] = useState<Parts>(empty),
        [fileBusy, setFileBusy] = useState(false)
    const [written, setWritten] = useState<Draft>(emptyDraft),
        draft = written.text,
        [skills, setSkills] = useState<BotSkill[]>([]),
        [skillsFailed, setSkillsFailed] = useState(false),
        [pointed, point] = useState(0)
    const [sending, setSending] = useState(false),
        [ready, setReady] = useState(false)
    const [unconfirmed, setUnconfirmed] = useState<UnconfirmedSend>()
    const [outgoing, setOutgoing] = useState<string>()
    const [error, setError] = useState(''),
        [notice, setNotice] = useState(''),
        [savingFailed, setSavingFailed] = useState(false),
        [partsFailed, setPartsFailed] = useState(false)
    const [nextPage, setNextPage] = useState<string>()
    const [pageSize, setPageSize] = useState(0)
    const [earlier, setEarlier] = useState(false),
        [loading, setLoading] = useState(false),
        [away, setAway] = useState(false)
    // The row to keep in place while earlier messages go in above it.
    const [held, hold] = useState<{ row?: string }>()
    const [undo, setUndo] = useState<UndoTurn & { below?: string }>()
    useEffect(() => {
        if (!undo) return
        const timer = setTimeout(() => setUndo(undefined), Math.max(0, undo.until - Date.now()))
        return () => clearTimeout(timer)
    }, [undo])
    const [options, setOptions] = useState(false),
        [model, setModel] = useState('')
    const [reconnect, setReconnect] = useState(0)
    const [expandedCall, expandCall] = useState(false)
    const [preview, setPreview] = useState<StoredFile>()
    const [work, openWork] = useState<WorkSelection>()
    const outcome = work && workOutcome(work, run, activity, messages)
    useEffect(() => {
        // Keep the child's exact result when the parent's live tools give way to stored messages.
        if (work && outcome && outcome !== 'unknown' && outcome !== work.outcome)
            openWork({ ...work, outcome })
    }, [work, outcome])
    const returnWork = useRef<WorkSelection['trigger'] | undefined>(undefined)
    function closeWork() {
        returnWork.current = work?.trigger
        openWork(undefined)
    }
    React.useLayoutEffect(() => {
        const trigger = returnWork.current
        if (work || !trigger) return
        returnWork.current = undefined
        const restore = () => focusControl(trigger.current ?? list.current?.getNativeScrollRef() ?? null)
        // Restore browser focus before the next key press. Native waits for the sheet to leave.
        if (Platform.OS === 'web') return restore()
        const frame = requestAnimationFrame(restore)
        return () => cancelAnimationFrame(frame)
    }, [work])
    const [refusals, setRefusals] = useState(new Map<string, string>())
    const [response, setResponse] = useState<{ call: string; busy?: boolean; error?: string; locked?: string }>()
    const [expandedTools, expandTools] = useState<string>()
    const resizingTools = useRef(false)
    const [actionId, setActionId] = useState<string>()
    const returnAction = useRef<string | undefined>(undefined)
    function closeActions() {
        returnAction.current = actionId
        setActionId(undefined)
    }
    const [replyId, returnTo] = useState<string>()
    const [match, setMatch] = useState(focus),
        [draftReady, setDraftReady] = useState(false)
    const bookmark = useRef(focus ? undefined : places.get(thread.id))
    const anchor = useRef(bookmark.current?.anchor)
    const positions = useRef(new Map<string, LineBox>())
    const offset = useRef(0),
        dragging = useRef(false),
        seen = useRef(false)
    const botPaused = bot?.status === 'paused'
    const [paused, pause] = useState(AppState.currentState === 'background')
    const cursor = useRef<(string | undefined)[]>(bookmark.current?.cursors.slice() ?? [undefined]),
        follow = useRef(!focus && !bookmark.current),
        live = useRef(true),
        counter = useRef(0),
        pending = useRef(false),
        list = useRef<FlatList<Message>>(null)
    // Browser wheel and key scrolling don't send native drag callbacks.
    const listWidth = useRef(0),
        dragWidth = useRef(0)
    const gesture = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
    React.useLayoutEffect(() => {
        dragging.current = false
        clearTimeout(gesture.current)
    }, [width])
    function beginGesture() {
        dragWidth.current = listWidth.current
        dragging.current = true
    }
    function endGesture() {
        dragging.current = false
        if (follow.current) settleStream()
    }
    function webScroll() {
        beginGesture()
        clearTimeout(gesture.current)
        gesture.current = setTimeout(endGesture, 260)
    }
    const scrolling =
        Platform.OS === 'web'
            ? {
                  tabIndex: 0 as const,
                  onWheel: webScroll,
                  onTouchMove: webScroll,
                  onPointerMove: (e: { nativeEvent: { buttons: number } }) => {
                      if (e.nativeEvent.buttons === 1) webScroll()
                  },
                  onKeyDown: (e: { nativeEvent: { key: string } }) => {
                      if (scrollKeys.includes(e.nativeEvent.key)) webScroll()
                  },
              }
            : Platform.OS === 'windows' ? {
                  // Dragging the scroll bar moves the mouse with its button down.
                  onPointerMove: (e: { nativeEvent: { buttons: number } }) => {
                      if (e.nativeEvent.buttons === 1) webScroll()
                  },
                  onKeyDown: (e: { nativeEvent: { key: string } }) => {
                      if (scrollKeys.includes(e.nativeEvent.key)) webScroll()
                  },
              } : {}
    useEffect(() => () => clearTimeout(gesture.current), [])
    const input = useRef<Draft>(emptyDraft),
        caret = useRef<number | undefined>(undefined),
        submitting = useRef(false)
    const id = thread.id,
        key = scope + id,
        name = bot?.name ?? label(thread)
    const { store, find, shown: finding } = useConversationFind(name)
    const found = finding.matches[finding.index]
    const speech = useChatSpeech(request, key + ':' + reconnect)
    const { state: audio, controls, options: voices } = speech
    const composer = useRef<React.ComponentRef<typeof Input>>(null)
    React.useLayoutEffect(() => {
        if (options || actionId || preview || work) controls?.stop()
    }, [controls, options, actionId, preview, work])
    useEffect(() => {
        if (!prefs.statusBar) return
        let active = true
        request<{ chosen?: string; botModelName: string; models: { name: string; model: string }[] }>(
            'models',
            { thread: id },
        )
            .then((result) => {
                if (active)
                    setModel(
                        result.models.find((v) => v.model === result.chosen)?.name ||
                            result.chosen ||
                            result.botModelName,
                    )
            })
            .catch(() => {
                if (active) setModel('')
            })
        return () => {
            active = false
        }
    }, [id, prefs.statusBar])
    const bodyHeight = useRef(0),
        listHeight = useRef(0)
    const stream = useRef<{ id: string; height: number } | undefined>(undefined),
        pastStart = useRef<string | undefined>(undefined)
    const layoutFrame = useRef<number | undefined>(undefined)
    useEffect(
        () => () => {
            if (layoutFrame.current !== undefined) cancelAnimationFrame(layoutFrame.current)
        },
        [],
    )
    function settleStream() {
        if (layoutFrame.current !== undefined) cancelAnimationFrame(layoutFrame.current)
        layoutFrame.current = requestAnimationFrame(() => {
            if (!follow.current || dragging.current || older) return
            const reply = stream.current
            if (
                run &&
                reply?.id === run &&
                pastStart.current !== run &&
                reading === 'PauseAtStart' &&
                listHeight.current > 0 &&
                !approval
            ) {
                const top = bodyHeight.current - reply.height - (short ? 5 : 15)
                const { forget, rest } = replyRest(
                    offset.current,
                    top,
                    bodyHeight.current - listHeight.current,
                    false,
                )
                if (forget) pastStart.current = run
                if (rest !== undefined) {
                    follow.current = false
                    setAway(true)
                    seek(rest)
                    return
                }
            }
            scrollToNewest()
        })
    }
    function jump() {
        if (loading) return
        focusControl(list.current?.getNativeScrollRef() ?? null)
        pastStart.current = run
        if (older || unconfirmed) {
            load(undefined, 'latest')
            return
        }
        latest()
        if (thread.attention?.hasNew && !seen.current) {
            seen.current = true
            request('seen', { thread: id }).catch(() => {
                seen.current = false
            })
        }
    }
    function latest() {
        offset.current = 0
        anchor.current = undefined
        follow.current = true
        dragging.current = false
        setAway(false)
        remember(places, id, undefined)
        requestAnimationFrame(scrollToNewest)
    }
    function scrollToNewest() {
        if (!follow.current || dragging.current) return
        const native = list.current?.getScrollResponder() as { scrollToEnd(options: { animated: boolean }): void } | null | undefined
        if (native) native.scrollToEnd({ animated: false })
        else list.current?.scrollToEnd({ animated: false })
    }
    const [place] = useState(() => createSeek(offset, run => { requestAnimationFrame(run) }, y => {
        if (!follow.current && !dragging.current)
            list.current?.scrollToOffset({ offset: y, animated: false })
    }))
    const seek = place.to
    const Cell = React.useMemo(
        () =>
            function MessageCell({
                item,
                style,
                children,
                onLayout,
                onFocusCapture,
            }: CellRendererProps<Message>) {
                React.useEffect(
                    () => () => {
                        positions.current.delete(item.id)
                    },
                    [item.id],
                )
                return (
                    <View
                        style={style}
                        {...{ onFocusCapture }}
                        {...(Platform.OS === 'web' ? { dataSet: { row: item.id } } : {})}
                        onLayout={(event) => {
                            onLayout?.(event)
                            const { y, height } = event.nativeEvent.layout
                            positions.current.set(item.id, { y, height })
                            const saved = anchor.current
                            if (saved?.id === item.id && !follow.current && !dragging.current)
                                seek(restoreAnchor(saved, { y, height }))
                        }}
                    >
                        {children}
                    </View>
                )
            },
        [],
    )
    function restoreLayout() {
        if (!ready) return
        if (!older && follow.current) settleStream()
        else if (!match && !dragging.current && offset.current > 0) {
            const saved = anchor.current
            const box = saved && positions.current.get(saved.id)
            seek(saved && box ? restoreAnchor(saved, box) : offset.current)
        }
    }
    const [cardAction, setCardAction] = useState<{
        id: string
        busy?: string
        error?: string
        status?: string
    }>()
    // A number holds the last history revision that might predate the write.
    const answering = useRef<'writing' | number | undefined>(undefined)
    const readingHistory = useRef(false)
    const [refreshCards, setRefreshCards] = useState(false)
    const suggested = useRef<string | undefined>(undefined)
    const suggestion = activity?.ruleSuggestion
    useEffect(() => {
        // Activity repeats the last notice on every delta. Only history carries the author's offer.
        if (!suggestion || suggested.current === suggestion.suggestionId) return
        suggested.current = suggestion.suggestionId
        setRefreshCards(true)
    }, [suggestion])
    useEffect(() => {
        if (!refreshCards || loading || sending || paused) return
        setRefreshCards(false)
        load(cursor.current.at(-1), 'cards', undefined, rowAfter(messages, cardAction?.id))
    }, [refreshCards, loading, sending, paused])

    async function chooseCard(message: Message, intent: Decision) {
        if (answering.current !== undefined || pending.current || loading || !live.current) return
        answering.current = 'writing'
        const revision = counter.current
        setCardAction({ id: message.id, busy: intent.action === 'open' ? 'Opening side chat…' : 'Saving…' })
        try {
            const result = await decide(request, thread, message, intent)
            if (!live.current) return
            if ('thread' in result) {
                if (counter.current !== revision) throw new Error('The conversation changed.')
                forked(result.thread)
            } else {
                setMessages((rows) => rows.map((row) => applyDecision(row, message, result)))
                if (
                    'reload' in result || message.outreach?.kind === 'draft_ready' ||
                    revision !== counter.current || readingHistory.current
                ) {
                    answering.current = counter.current
                    setCardAction({ id: message.id, busy: 'Checking the conversation…' })
                    setRefreshCards(true)
                    return
                }
            }
            setCardAction(undefined)
        } catch (e) {
            if (!live.current) return
            setCardAction({
                id: message.id,
                error: decisionFailure(intent, e),
                status: message.suggestion?.status ?? message.outreach?.approval?.state,
            })
            if (intent.action !== 'open') {
                answering.current = counter.current
                setRefreshCards(true)
            }
        } finally {
            if (answering.current === 'writing') answering.current = undefined
        }
    }

    async function load(
        before?: string,
        mode: 'refresh' | 'older' | 'newer' | 'latest' | 'signal' | 'cards' | 'next' | 'quote' | 'extend' = 'refresh',
        link?: { target: string; reply?: string },
        below?: string,
    ) {
        const revision = ++counter.current
        readingHistory.current = true
        if (mode !== 'signal' && mode !== 'cards') {
            setLoading(true)
            setError('')
        }
        try {
            const around = link
                ? link.target
                : mode === 'next'
                  ? nextPage
                  : mode === 'latest' || before || ready
                    ? undefined
                    : match
            // While reading, a sliding newest page can evict the row that holds our place. What is held
            // stays, and only its last page is read again.
            const holds = mode === 'extend' || ((find.view.open || !!match || !follow.current) && !around &&
                (mode === 'refresh' || mode === 'signal' || mode === 'cards'))
            let at: HistoryCursor = before ? { before }
                : !holds ? {}
                : messages.length ? refreshCursor(messages, pageSize, below)
                : { from: bookmark.current?.first }
            let page: History
            try {
                page = await request<History>('history', { thread: id, around, ...at })
            } catch (e) {
                if (before || !(at.from || at.before) || (e as { status?: number })?.status !== 404) throw e
                if (!live.current || revision !== counter.current) return
                at = {}
                page = await request<History>('history', { thread: id })
            }
            if (!live.current || revision !== counter.current) return
            const rows = holds ? joinPage(messages, page.messages, at.before) : page.messages
            if (typeof answering.current === 'number' && revision > answering.current) {
                answering.current = undefined
                setCardAction((action) => {
                    if (!action?.error) return undefined
                    const row = rows.find((m) => m.id === action.id)
                    const status = row?.suggestion?.status ?? row?.outreach?.approval?.state
                    return row && status === action.status ? action : undefined
                })
            }
            if (mode === 'cards') {
                // Leave streaming text, queued sends, the reading position and the run subscription alone.
                setMessages((held) => refreshDecisions(held, joinPage(held, page.messages, at.before)))
                return
            }
            if (link) {
                const state = quoteTarget(page.messages, link.target)
                if (
                    state !== 'current' ||
                    !page.messages.some((item) => item.id === link.target && shown(item))
                ) {
                    setNotice(
                        state === 'earlier'
                            ? 'This quote is from an earlier version.'
                            : 'This message is no longer visible.',
                    )
                    if (!link.reply) returnTo(undefined)
                    return
                }
                setNotice('')
                returnTo(link.reply)
            } else if (mode === 'older' || mode === 'newer' || mode === 'latest' || mode === 'next')
                returnTo(undefined)
            if (mode === 'older' || mode === 'newer' || mode === 'next' || link) {
                anchor.current = undefined
                dragging.current = false
                follow.current = false
                offset.current = 0
            }
            if (mode === 'next' || link) {
                cursor.current = [undefined]
                setMatch(around)
            }
            if (mode === 'older') cursor.current.push(before)
            if (mode === 'newer') cursor.current.pop()
            if (mode === 'latest') {
                cursor.current = [undefined]
                setMatch(undefined)
                if (unconfirmed) {
                    if (appearedInHistory(unconfirmed, page.messages))
                        setUnconfirmed({ ...unconfirmed, match: true })
                    else {
                        setUnconfirmed(undefined)
                        setNotice('Check the latest messages before sending your draft again.')
                    }
                }
                latest()
            }
            seen.current = false
            updated(page.summary)
            if (holds && match && !rows.some(row => row.id === match)) setMatch(undefined)
            if (mode === 'extend') find.more()
            setMessages(held => holds ? joinPage(held, page.messages, at.before) : page.messages)
            setResponse(current => current?.busy ? current : undefined)
            if (!page.summary.activeRunId || page.summary.activeRunId !== run) setActivity(undefined)
            setRun(page.summary.activeRunId ?? undefined)
            // Rows kept above the page that was read say nothing new about what comes before them.
            if (!holds || rows[0]?.id !== messages[0]?.id || rows[0]?.id === page.messages[0]?.id)
                setEarlier(page.hasEarlier)
            setNextPage(page.next)
            setPageSize(page.pageSize)
            setReady(true)
            if (!before && !around && follow.current && page.summary.attention?.hasNew) {
                seen.current = true
                request('seen', { thread: id }).catch(() => {
                    seen.current = false
                })
            }
            if (page.summary.attention?.failed) setNotice('The last run failed.')
            const saved = bookmark.current
            bookmark.current = undefined
            if (mode === 'extend') hold({ row: messages[0]?.id })
            else if (saved) {
                if (saved.anchor && page.messages.some((m) => m.id === saved.anchor?.id)) {
                    anchor.current = saved.anchor
                    setAway(true)
                    seek(saved.offset)
                } else if (canRestore(saved, page.messages[0]?.id, width)) {
                    setAway(true)
                    seek(saved.offset)
                } else if (before) seek(0)
                else latest()
            } else if (around && (!ready || link || mode === 'next')) {
                const index = page.messages.filter(shown).findIndex((m) => m.id === around)
                if (index >= 0)
                    requestAnimationFrame(() =>
                        list.current?.scrollToIndex({ index, viewPosition: 0.35, animated: false }),
                    )
                else setNotice('This message is no longer visible.')
            } else if (!before && !around && follow.current && mode !== 'latest') settleStream()
            else if (mode === 'newer' || mode === 'older') {
                setAway(!before)
                if (mode === 'older') {
                    // The adjacent messages are at the foot of the previous page.
                    requestAnimationFrame(() => {
                        if (!dragging.current) list.current?.scrollToEnd({ animated: false })
                    })
                } else seek(0)
            }
            // A refresh or the end of a run must leave readers at their current offset.
        } catch (e) {
            if (revision !== counter.current) return
            if (typeof answering.current === 'number') {
                setCardAction(undefined)
                setError('Couldn’t check the result. Reload the conversation before responding again.')
            } else if (mode === 'cards') {
                setError('Couldn’t refresh suggestions. Reload the conversation.')
            } else if (link && (e as { status?: number })?.status === 404) {
                setNotice('This message is no longer visible.')
                if (!link.reply) returnTo(undefined)
            } else setError(failure(e))
        } finally {
            if (revision === counter.current) {
                readingHistory.current = false
                setLoading(false)
            }
        }
    }
    useEffect(() => {
        live.current = true
        ordered(key, () =>
            Promise.allSettled([
                request<string | null>('draft', { thread: id }),
                request<string | null>('parts', { thread: id }),
            ]),
        )
            .then(([v, raw]) => {
                if (!live.current) return
                if (v.status === 'fulfilled') show({ text: v.value || '', marks: [] })
                else setSavingFailed(true)
                if (raw.status === 'fulfilled') {
                    const { skills: marks, ...saved } = decode(raw.value)
                    setParts(saved)
                    if (marks) show({ ...input.current, marks: standing(input.current.text, marks) })
                } else setPartsFailed(true)
            })
            .catch(() => setPartsFailed(true))
            .finally(() => {
                if (live.current) {
                    setDraftReady(true)
                    load(cursor.current.at(-1))
                }
            })
        return () => {
            live.current = false
            counter.current++
        }
    }, [id])
    const lastChange = useRef(change)
    const reactionReads = useRef(new Map<string, number>())
    const applyChange = React.useEffectEvent(() => {
        if (change.history) {
            if (!run && !loading && !pending.current && !sending && !error)
                load(cursor.current.at(-1), 'signal')
            return
        }
        for (const message of change.reactions) {
            if (!messages.some((row) => row.id === message)) continue
            const reads = reactionReads.current
            const seq = (reads.get(message) ?? 0) + 1
            reads.set(message, seq)
            request<Reaction[]>('reactions', { thread: id, message })
                .then((reactions) => {
                    if (live.current && reads.get(message) === seq)
                        setMessages((rows) =>
                            rows.map((row) => (row.id === message ? { ...row, reactions } : row)),
                        )
                })
                .catch(() => {
                    if (live.current)
                        setNotice('Reactions may be out of date. Reload this chat to check.')
                })
                .finally(() => {
                    if (reads.get(message) === seq) reads.delete(message)
                })
        }
    })
    useEffect(() => {
        if (lastChange.current === change || !ready || paused) return
        lastChange.current = change
        applyChange()
    }, [change, ready, paused])
    const onReturn = React.useEffectEvent(() => {
        if (refreshOnReturn('background', 'active', draftReady, pending.current))
            load(cursor.current.at(-1))
    })
    useEffect(() => {
        let background = AppState.currentState === 'background'
        const observation = AppState.addEventListener('change', (next) => {
            if (next === 'background') {
                background = true
                pause(true)
            } else if (next === 'active' && background) {
                background = false
                pause(false)
                onReturn()
            }
        })
        return () => observation.remove()
    }, [])
    // Navigation and scrolling can change while a subscription is open.
    const refreshAfterRun = React.useEffectEvent(() => load(cursor.current.at(-1)))
    useEffect(() => {
        if (paused || !run) return
        let watching = true
        const subscription = nextSubscription()
        request<{ status: string; reason?: string }>(
            'watch',
            { thread: id, run, subscription },
            (next) => {
                if (!watching || 'kind' in next) return
                // A fresh watch can replay the same reply from the beginning after foregrounding.
                setActivity(previous => previous && previous.text.length > next.text.length &&
                    (!next.message || next.message === previous.message) && previous.text.startsWith(next.text)
                    ? { ...next, message: previous.message, text: previous.text }
                    : next)
            },
        )
            .then((end) => {
                if (!watching) return
                // Retain the text until history replaces it, but stop offering actions on the ended run.
                setRun(undefined)
                setNotice(
                    end.status === 'failed'
                        ? end.reason || 'The run failed.'
                        : end.status === 'cancelled'
                          ? 'Stopped.'
                          : '',
                )
                refreshAfterRun()
            })
            .catch((e) => {
                if (watching) setError(failure(e))
            })
        return () => {
            watching = false
            request('unwatch', { run, subscription }).catch(() => {})
        }
    }, [run, reconnect, paused])
    function show(next: Draft) {
        input.current = next
        setWritten(next)
    }
    function edit(next: Draft) {
        const { text, marks } = input.current
        show(next)
        if (submitting.current) return
        if (next.marks !== marks) keepParts(parts)
        if (next.text === text) return
        ordered(key, () => request('saveDraft', { thread: id, text: next.text }))
            .then(() => setSavingFailed(false))
            .catch(() => setSavingFailed(true))
    }
    function typed(text: string, composing: boolean) {
        const next = typeText(input.current, text, skills, composing)
        if (next.word && next.word.at !== input.current.word?.at) loadSkills()
        caret.current = next.caret
        point(0)
        edit(next)
    }
    function tryJob() {
        if (blocked || input.current.text || parts.files.length || parts.quote || submitting.current) return
        const job = starter?.computer
            ? 'Check which tools are installed on your computer. Tell me what you found and suggest one task you can do with them.'
            : 'Help me plan my day. Ask about my priorities and deadlines, then suggest what to do first.'
        edit(replaceText(input.current, job))
        composer.current?.focus()
    }
    function pick(skill: BotSkill) {
        const next = choose(input.current, skill)
        caret.current = next.caret
        edit(next)
        composer.current?.focus()
    }
    // Asked for only when a person types @, so a chat without skills costs nothing.
    function loadSkills() {
        setSkillsFailed(false)
        request<BotSkills>('botSkills', { bot: thread.botId }).then(
            result => { if (live.current) setSkills(result.skills) },
            () => { if (live.current) setSkillsFailed(true) },
        )
    }
    // The field moves its caret to the end when the text is not what the person typed.
    React.useLayoutEffect(() => {
        const at = caret.current
        if (at === undefined) return
        caret.current = undefined
        const field = composer.current as unknown as {
            setSelection?: (start: number, end: number) => void
            setSelectionRange?: (start: number, end: number) => void
        } | null
        if (field?.setSelectionRange) field.setSelectionRange(at, at)
        else field?.setSelection?.(at, at)
    }, [written])
    function saveParts(next: Parts) {
        setParts(next)
        keepParts(next)
    }
    function keepParts(next: Parts) {
        const text = encode({ ...next, skills: input.current.marks })
        ordered(key, () => request('saveParts', { thread: id, text }))
            .then(() => setPartsFailed(false))
            .catch(() => setPartsFailed(true))
    }
    useEffect(() => {
        if (!delivery || delivery.thread !== id || !draftReady || fileBusy || sending) return
        if (savingFailed || partsFailed || speech.dictating) {
            delivery.fail('Check your current draft, then share again.')
            return
        }
        delivery.add(parts.files.length, (text, files) => {
            if (!live.current) throw new Error('The chat was closed.')
            setPreview(undefined)
            setOptions(false)
            setActionId(undefined)
            expandCall(false)
            if (text) edit(replaceText(input.current, recover(input.current.text, text)))
            if (files.length) saveParts({ ...parts, files: [...parts.files, ...files] })
        })
    }, [delivery, id, draftReady, fileBusy, sending])
    const transfer = React.useEffectEvent((ticket?: number, problem?: string) => {
        if (problem) {
            fileProblem(problem)
            return
        }
        if (!ready || !draftReady || attaching.current || fileBusy || sending || run || speech.dictating || paused) {
            fileProblem('Wait until the chat is ready, then attach the file again.')
            return
        }
        if (ticket !== undefined) attach(undefined, ticket)
    })
    useEffect(() => {
        if (work || preview || actionId || options || expandedCall) return
        return composerTransfers((ticket, problem) => transfer(ticket, problem), composer.current)
    }, [work, preview, actionId, options, expandedCall, id])
    async function attach(remove?: Attachment, ticket?: number) {
        if (attaching.current || fileBusy || sending || !draftReady) return
        attaching.current = true
        setFileBusy(true)
        fileProblem('')
        progress(undefined)
        try {
            if (remove) {
                await request('detach', { thread: id, file: remove.id })
                saveParts({ ...parts, files: parts.files.filter((f) => f.id !== remove.id) })
            } else {
                const file = await request<(Attachment & { problem?: string }) | null>(
                    'attach',
                    { thread: id, count: parts.files.length, ticket },
                    (event) => {
                        if ('kind' in event && event.kind === 'upload' && event.total && event.sent)
                            progress(Math.floor((100 * event.sent) / event.total))
                    },
                )
                if (file?.problem) fileProblem(file.problem)
                else if (file) saveParts({ ...parts, files: [...parts.files, file] })
            }
        } catch (e) {
            fileProblem(failure(e))
        } finally {
            attaching.current = false
            setFileBusy(false)
            progress(undefined)
        }
    }
    async function send(busy?: 'queue' | 'steer') {
        const sent = closeList(input.current)
        if (!enable || pending.current || attaching.current || sent.text !== draft)
            return
        pending.current = true
        setSending(true)
        setError('')
        fileProblem('')
        setNotice('')
        setOutgoing(draft)
        submitting.current = true
        show(emptyDraft)
        // Send can't be pressed again yet, and Windows and Linux would move focus to another control.
        if (Platform.OS === 'windows' || linux) composer.current?.focus()
        try {
            const result = await ordered(key, async () => {
                let accepted = false
                try {
                    const result = await request<{ message: Message; run: string }>('send', {
                        thread: id,
                        text: draft,
                        skills: sent.marks,
                        run,
                        busy,
                        files: parts.files.map((f) => f.id),
                        quote: parts.quote?.id,
                    })
                    accepted = true
                    return result
                } finally {
                    submitting.current = false
                    if (!accepted) input.current = putBack(sent, input.current)
                    if (live.current) {
                        setOutgoing(undefined)
                        setWritten(input.current)
                        if (accepted) setParts(empty)
                    }
                    // Preserve the original draft on disk until the server acknowledges the turn.
                    const { text, marks } = input.current
                    const saves = await Promise.allSettled([
                        request('saveDraft', { thread: id, text }),
                        request('saveParts', { thread: id, text: encode({ ...(accepted ? empty : parts), skills: marks }) }),
                    ])
                    if (live.current) {
                        setSavingFailed(saves[0].status === 'rejected')
                        setPartsFailed(saves[1].status === 'rejected')
                    }
                }
            })
            if (!live.current) return
            if (match || cursor.current.length > 1 || messages.length >= pageSize)
                await load(undefined, 'latest')
            else
                setMessages((previous) => [
                    ...previous.filter((item) => item.id !== result.message.id),
                    result.message,
                ])
            setUndo(undefined)
            setRun(result.run)
            latest()
        } catch (e) {
            const status = (e as { status?: number })?.status
            if (status && status >= 400 && status < 500 && status !== 408) {
                setError(failure(e))
            } else {
                setUnconfirmed({ text: draft, parts, previous: new Set(messages.map(row => row.id)) })
                setError('Couldn’t confirm delivery. Check the latest messages before sending again.')
            }
        } finally {
            pending.current = false
            setSending(false)
        }
    }
    function removed(result: Removed) {
        if (!actionId) return
        const offer = undoOffer(actionId, result, Date.now())
        const first = messages.findIndex((row) => result.ids.includes(row.id))
        const below = messages.slice(first).find((row) => !row.pending && !result.ids.includes(row.id))?.id
        setUndo(offer && { ...offer, below })
        setNotice(offer ? '' : 'Message removed.')
        if (parts.quote && result.ids.includes(parts.quote.id)) saveParts({ ...parts, quote: undefined })
        setMessages((rows) => rows.filter((row) => !result.ids.includes(row.id)))
        setActionId(undefined)
        if (match && result.ids.includes(match)) load(undefined, 'latest')
        else load(cursor.current.at(-1))
    }
    async function restore() {
        if (!undo || pending.current) return
        pending.current = true
        setSending(true)
        setError('')
        try {
            await request('undoTurn', { thread: id, message: undo.message })
            setUndo(undefined)
            setNotice('')
            await load(cursor.current.at(-1), 'refresh', undefined, undo.below)
        } catch (e) {
            setError(failure(e))
        } finally {
            pending.current = false
            setSending(false)
        }
    }
    async function control(action: string, call?: string, approve?: boolean, approveFor15Minutes?: boolean) {
        if (sending) return
        setSending(true)
        setError('')
        try {
            await request(action, { thread: id, run, call, approve, ...(approveFor15Minutes ? { approveFor15Minutes } : {}) })
        } catch (e) {
            setError(failure(e))
        } finally {
            setSending(false)
        }
    }
    const older = cursor.current.length > 1 || !!match
    const uncertainDecision = !!error && typeof answering.current === 'number'
    const returnToReload = useRef(false)
    function retryConversation() {
        returnToReload.current = uncertainDecision
        if (unconfirmed) jump()
        else load(cursor.current.at(-1))
        setReconnect((v) => v + 1)
    }
    const blocked = !!work || !!error || loading || sending || paused || botPaused || !!run || fileBusy ||
        !ready || !draftReady || speech.dictating || answering.current !== undefined
    async function answerCard(message: Message, card: AgentCard, answer: CardAnswer) {
        const call = card.toolCallId
        if (blocked || refusals.has(call) || !live.current || pending.current || answer.toolCallId !== call ||
            !message.cards?.includes(card) || answerState(messages, message, card, older)) return
        pending.current = true
        setSending(true)
        setResponse({ call, busy: true })
        try {
            const result = await request<{ message: Message; run: string }>('send', { thread: id, answer })
            if (!live.current) return
            setResponse({ call, locked: 'Answered' })
            setMessages(rows => [...rows.filter(row => row.id !== result.message.id), result.message])
            setUndo(undefined)
            setRun(result.run)
            latest()
        } catch (reason) {
            if (!live.current) return
            const status = (reason as { status?: number })?.status
            if (status === 400) setResponse({ call, error: 'Check your answer and try again.' })
            else if (status === 403 || status === 404 || status === 409) {
                const reason = status === 403 ? 'You can’t answer this card.' :
                    status === 404 ? 'This card is unavailable.' : 'This card is no longer open.'
                setRefusals(previous => new Map(previous).set(call, reason))
                setResponse(undefined)
                if (status === 409) await load(undefined, 'latest')
            } else {
                // A dropped response may hide a successful write. Check without repeating the POST.
                setResponse({ call, locked: 'Check the conversation before answering again.' })
                await load(undefined, 'latest')
                if (live.current) setNotice('Couldn’t confirm the answer. Check the conversation.')
            }
        } finally {
            pending.current = false
            setSending(false)
        }
    }
    const delegation = { request, bots, thread: id, open: openWork }
    const fixes = useSkillFixes(request, id, change, !!run)
    const dreams = useDreams(request, thread.isMain && !thread.isShared ? thread.botId : undefined, change)
    const visible = React.useMemo(() => messages.filter(shown), [messages])
    const excerpt = c.quiet && width >= layout.phone && !older && !match && !error
        ? messagePreview(visible.at(-1)) : undefined
    useEffect(() => {
        previewText(excerpt ? { id, text: excerpt } : undefined)
        return () => previewText(undefined)
    }, [id, excerpt, previewText])
    // Search and quote destinations use their ungrouped message indices.
    const history = match ? undefined : toolGroups(visible, run)
    const placed = placeFixes(fixes.shown, history?.rows ?? visible, !older)
    const fixLines = (rows: SkillFix[] = []) => rows.map(fix => <SkillFixLine key={fix.id} bot={name}
        {...{ fix, fixes, messages, openSkill }} openMessage={target => load(undefined, 'quote', { target })} />)
    const dreamt = placeFixes(dreams.shown, history?.rows ?? visible, !older)
    const dreamLines = (rows: typeof dreams.shown = []) => rows.map(dream => <DreamLine key={dream.id} bot={name} {...{ dream, dreams }}
        openMessage={({ threadId, messageId }) => threadId === id ? load(undefined, 'quote', { target: messageId })
            : openMessage({ thread: threadId, id: messageId })} />)
    const liveId = activity?.message ?? run ?? 'live'
    const liveText = older || visible.some(m => m.id === liveId) ? '' : activity?.text ?? ''
    // What is on screen is what find reads: the messages shown, then the reply being written.
    const searched = React.useMemo<Message[]>(() => liveText ? [...visible, {
        id: liveId, role: 'assistant', text: liveText, createdAt: '', files: [], tools: [],
        pending: false, steers: false, owned: false, scheduled: false, edited: false,
    }] : visible, [visible, liveId, liveText])
    const incomplete = earlier || cursor.current.length > 1
    useEffect(() => find.update(searched, incomplete), [find, searched, incomplete])
    const matchPlace = useRef<MatchPlace>(undefined)
    const landing = useRef<(() => void) | undefined>(undefined)
    useEffect(() => () => landing.current?.(), [])
    function bring(row: string, measure: LandingHost['measure'], landed: () => void, goal?: typeof rowOffset) {
        const at = visible.findIndex(m => m.id === row)
        const index = history && at >= 0 ? history.positions.filter(position => position <= at).length - 1 : at
        landing.current?.()
        follow.current = dragging.current = false
        anchor.current = undefined
        let tries = 0
        landing.current = land({
            frame: run => { requestAnimationFrame(run) },
            measure,
            approach: () => {
                if (index < 0) list.current?.scrollToEnd({ animated: false })
                else list.current?.scrollToIndex({
                    index,
                    viewPosition: 0.5,
                    viewOffset: -aim(tries++) * listHeight.current,
                    animated: false,
                })
                return bodyHeight.current
            },
            scroll: y => {
                offset.current = y
                list.current?.scrollToOffset({ offset: y, animated: false })
            },
            interrupted: () => dragging.current,
            landed: y => {
                offset.current = y ?? offset.current
                anchor.current = anchorAt(positions.current, offset.current)
                const fits = bodyHeight.current <= listHeight.current
                follow.current = fits && !older
                setAway(!fits)
                landed()
            },
        }, goal)
        return history?.rows[index]?.id
    }
    const known = () => ({ offset: offset.current, view: listHeight.current, body: bodyHeight.current })
    const scroller = () => list.current?.getNativeScrollRef() as Parameters<typeof measureMatch>[0]
    const holdRow = React.useEffectEvent((row: string) => bring(row, done =>
        measureRow(scroller(), row, positions.current.get(row)?.y, known(), done), () => {}, rowOffset))
    useEffect(() => {
        if (held?.row) holdRow(held.row)
    }, [held])
    const showMatch = React.useEffectEvent(() => {
        if (!found) return
        const row = bring(found.message, done => measureMatch(scroller(), matchPlace.current, known(), done), () => {
            if (!match) keepPlace()
        })
        if (row && history?.groups.has(row)) expandTools(row)
    })
    useEffect(() => {
        if (finding.landing) showMatch()
    }, [finding.landing])
    function keepPlace(near = false) {
        if (messages.length) remember(places, id, near ? undefined : {
            first: messages[0].id,
            width,
            anchor: anchor.current,
            offset: offset.current,
            cursors: cursor.current.slice(),
        })
    }
    const findButton = useRef<React.ComponentRef<typeof View>>(null)
    const giveBack = useRef<() => boolean>(() => true)
    const [asked, ask] = useState({ taken: true })
    function openFind(back = holdFocus()) {
        if (!find.view.open) giveBack.current = back
        find.show()
        ask({ taken: false })
    }
    function closeFind() {
        find.close()
        if (!giveBack.current()) composer.current?.focus()
    }
    const [chosen, setChosen] = useState<string>()
    const choosing = useRef(false)
    function chooseMatch() {
        if (!found || !visible.some(m => m.id === found.message)) return closeFind()
        choosing.current = true
        setChosen(found.message)
        find.close()
    }
    const searchEarlier = () => load(messages[0]?.id, 'extend')
    const openWanted = React.useEffectEvent(async (request: FindRequest) => {
        took()
        if (!messages.some(m => m.id === request.message)) await load(undefined, 'quote', { target: request.message })
        if (live.current) find.show(request)
    })
    useEffect(() => {
        if (wanted && ready) openWanted(wanted)
    }, [wanted, ready])
    const findReady = React.useEffectEvent(() => ready && !preview && !expandedCall)
    const findHere = React.useEffectEvent(() => openFind())
    useEffect(() => shortcuts.conversation({
        ready: () => findReady(), open: () => find.view.open, find: () => findHere(), next: find.next, previous: find.previous,
    }), [shortcuts, find])
    const inFind = useRef(false)
    const escapeFind = React.useEffectEvent(() => inFind.current ? closeFind() : find.close())
    const findShown = finding.open && !expandedCall
    useEffect(() => findShown ? watchEscape(() => escapeFind()) : undefined, [findShown])
    const content = (m: Message, index: number) => {
        const marks = find.marksFor(m.id)
        return <FoundIn marks={marks} place={matchPlace}>{message(m, index, !!marks?.current)}</FoundIn>
    }
    const message = (m: Message, index: number, current: boolean) => {
        const outreach = outreachFor(m)
        const rule = suggestionFor(m, thread)
        const cardControls = {
            disabled: loading || sending || answering.current !== undefined,
            busy: cardAction?.id === m.id ? cardAction.busy : undefined,
            error: cardAction?.id === m.id ? cardAction.error : undefined,
            choose: (intent: Decision) => chooseCard(m, intent),
        }
        const previewQuote = quoteDraft(m)
        const user = m.role === 'user'
        const mine = user && m.owned
        const bubble = mine && (!document || quiet)
        const showAuthor = (!bubble && (!quiet || m.role !== 'assistant' || !!outreach)) || thread.isShared
        const readingAloud = audio.phase === 'playing' && audio.id === m.id
        const contextual = quiet && !m.pending && !m.edited && !readingAloud && (m.versions?.length ?? 0) < 2
        const buttons = (
            <MessageActions
                quiet={contextual}
                style={[
                    s.row,
                    {
                        justifyContent: bubble ? 'flex-end' : 'flex-start',
                        gap: 0,
                        marginVertical: quiet ? -layout.small : bubble ? -5 : -3,
                        flexWrap: 'wrap',
                    },
                ]}
            >
                {m.pending ? (
                    <T kind="sub">{m.steers ? 'Steering requested' : 'Queued'}</T>
                ) : <TimestampLabel at={m.createdAt} format={prefs.time} />}
                {m.edited && <T kind="sub">  Edited</T>}
                {(m.versions?.length ?? 0) > 1 && <T kind="sub">  {m.versions!.length} versions</T>}
                {desktop && canCopy(m) && <Copy text={m.text} label="Copy" disabled={sending || fileBusy} />}
                {previewQuote && (
                    <Button
                        title="Quote message"
                        style={
                            bubble ? undefined : { flexDirection: 'row', gap: 6, paddingHorizontal: 9 }
                        }
                        disabled={sending || fileBusy || !draftReady}
                        press={() => saveParts({ ...parts, quote: previewQuote })}
                    >
                        <Icon name="Reply" size={18} color={c.sub} />
                        {!bubble && <T kind="sub">Reply</T>}
                    </Button>
                )}
                {m.role === 'assistant' && canCopy(m) && voices?.speak.selected && (
                    <SpeechButton
                        title={readingAloud ? 'Stop reading' : 'Read aloud'}
                        disabled={speech.dictating || audio.phase === 'call'}
                        press={() => readingAloud ? controls?.stop()
                            : controls?.play(request, { messageId: m.id }, voices.limits)}
                    >
                        <Icon name={readingAloud ? 'Stop' : 'Speaker'} color={readingAloud ? c.live : c.sub} />
                    </SpeechButton>
                )}
                <View>
                    <Button
                        ref={node => {
                            if (node && returnAction.current === m.id) {
                                returnAction.current = undefined
                                focusControl(node)
                            }
                        }}
                        title={'Message actions, ' + (mine ? 'your message' : user ? 'shared message' : 'reply') + ' ' + (index + 1)}
                        disabled={sending || fileBusy}
                        press={() => setActionId(m.id)}
                        hold={() => setActionId(m.id)}
                        icon={desktop ? undefined : '…'}
                    >
                        {desktop && <View style={s.row}>
                            <Icon name="More" color={c.sub} size={desktop.text.sub.fontSize} />
                            <T kind="sub">More</T>
                        </View>}
                    </Button>
                </View>
            </MessageActions>
        )
        return (
            <MessageRow
                quiet={contextual}
                ref={node => {
                    if (!node || m.id !== chosen || !choosing.current) return
                    choosing.current = false
                    focusControl(node)
                }}
                {...(Platform.OS === 'web' && m.id === chosen ? { tabIndex: -1 as const } : {})}
                {...((Platform.OS === 'web' || Platform.OS === 'windows') && !sending && !fileBusy ? {
                    onContextMenu: (event: MessageContextEvent) => {
                        if (Platform.OS === 'web' && (event.target?.closest('a,textarea,input') || event.target?.ownerDocument?.getSelection?.()?.toString())) return
                        event.preventDefault()
                        setActionId(m.id)
                    },
                    // Windows has no context menu event. It reports the right button on its own.
                    onAuxClick: (event: { nativeEvent: { button: number } }) => {
                        if (Platform.OS === 'windows' && event.nativeEvent.button === 2) setActionId(m.id)
                    },
                    onKeyDown: (event: { nativeEvent: { key: string; shiftKey?: boolean }; preventDefault(): void }) => {
                        if (event.nativeEvent.key !== 'F10' || !event.nativeEvent.shiftKey) return
                        event.preventDefault()
                        setActionId(m.id)
                    },
                } : {})}
                style={{
                    alignSelf: bubble ? 'flex-end' : 'stretch',
                    maxWidth: bubble ? '85%' : measure ?? '100%',
                    gap: bubble ? 4 : 1,
                    paddingVertical: quiet ? 0 : layout.gap,
                    outlineColor: c.sub,
                }}
            >
                {current && <Ring />}
                {match === m.id && cursor.current.length === 1 && (
                    <T color={c.live} kind="name">
                        {replyId ? 'Quoted message' : 'Selected message'}
                    </T>
                )}
                {showAuthor && (
                    <View style={[s.row, { gap: layout.gap, flexWrap: 'wrap' }, bubble && { alignSelf: 'flex-end' }]}>
                        {!user && <Face bot={bot} size={desktop?.portrait ?? layout.portrait} />}
                        <View style={!bubble && s.fill}>
                            <T kind="name">
                                {mine ? 'You' : user ? 'Member' : m.role === 'assistant' ? name : m.role}
                            </T>
                        </View>
                        {outreach && <T kind="sub">On its own</T>}
                    </View>
                )}
                <View
                    style={
                        bubble
                            ? {
                                  maxWidth: measure,
                                  backgroundColor: c.mine,
                                  alignSelf: 'flex-end',
                                  borderRadius: layout.bubble,
                                  paddingHorizontal: layout.space,
                                  paddingTop: layout.inset,
                                  paddingBottom: quiet ? layout.inset : layout.gap,
                                  gap: 3,
                              }
                            : { paddingLeft: width > 440 && !document ? (desktop?.portrait ?? layout.portrait) + layout.gap : layout.tiny, gap: desktop?.gap ?? 6 }
                    }
                >
                    {m.quote && (
                        <Button
                            title={
                                'Open quoted message from ' +
                                (m.quote.author || 'the conversation') +
                                ': ' +
                                (m.quote.text || 'Attachment')
                            }
                            disabled={loading}
                            press={() => load(undefined, 'quote', { target: m.quote!.id, reply: m.id })}
                            style={{ alignItems: 'stretch', paddingHorizontal: 0, paddingVertical: 4 }}
                        >
                            <View style={[s.row, { gap: 7 }]}>
                                <Icon name="Reply" size={18} color={c.sub} />
                                <View style={s.fill}>
                                    <T one kind="name">
                                        {m.quote.author || 'Quoted message'}
                                    </T>
                                    <T kind="sub" one>
                                        {m.quote.text || 'Attachment'}
                                    </T>
                                </View>
                            </View>
                        </Button>
                    )}
                    {!!m.text && <Reply format={!user} copy={canCopy(m)} text={m.text} blocks={m.blocks}
                        skills={m.skills} openSkill={m.skills && openSkill} />}
                    {m.files.map((f, i) => (
                        <Button
                            title={'Open ' + f.name}
                            key={f.id}
                            press={() => setPreview(f)}
                            style={[s.row, { justifyContent: 'flex-start', paddingHorizontal: 0 }]}
                        >
                            <Icon name="File" color={c.intent} />
                            <View style={{ flexShrink: 1 }}>
                                <FoundWords color={c.intent} one part={filePart(i)} text={f.name} />
                            </View>
                        </Button>
                    ))}
                    {m.tools.map((t, i) => (
                        <FoundWords kind={t.includes(' ') ? 'sub' : 'mono'} key={i} one part={toolPart(i)} text={t} />
                    ))}
                    {m.lookups?.map((item, i) => (
                        <LookupCard key={item.toolCallId} index={i} {...{ item, request, openPage, openMessage }} />
                    ))}
                    {m.connectOffers?.map((offer) => (
                        <ConnectCard key={offer.toolCallId} offer={offer} request={request} manage={manage} />
                    ))}
                    {m.proposals?.map((item) => (
                        <ProposeCard key={item.toolCallId} proposal={item.proposal} bot={name} request={request}
                            manage={manage} waiting={false} connection={item.connection}
                            answer={() => undefined} />
                    ))}
                    {m.cards?.map((card, i) => {
                        const state = response?.call === card.toolCallId ? response : undefined
                        return <AgentCardView key={card.toolCallId} card={card} index={i}
                            locked={answerState(messages, m, card, older) ??
                                refusals.get(card.toolCallId) ?? state?.locked}
                            disabled={blocked} sending={state?.busy} error={state?.error}
                            send={answer => answerCard(m, card, answer)} />
                    })}
                    {m.skillAnswers?.map(answer =>
                        <AnsweredSkill key={answer.toolCallId} answer={answer} openSkill={openSkill} />)}
                    {m.handoffs?.map((item, i) => {
                        const source = item.source
                        const liveWork = source && source.run === run && item.outcome === 'running'
                            ? activity?.tools.find(tool => tool.toolCallId === source.call)?.handoff : undefined
                        return <Delegation key={source?.call ?? item.target?.run} index={i}
                            item={liveWork ? { ...liveWork, source } : item} {...delegation} />
                    })}
                    {!!m.links?.length && <ReplyLinks links={m.links} searched />}
                    {!!m.reactions?.length && (
                        <T kind="sub">
                            {m.reactions
                                .map(
                                    (v) =>
                                        (reactions.find(([key]) => key === v.key)?.[2] || v.key) +
                                        ' ' +
                                        v.count,
                                )
                                .join('  ')}
                        </T>
                    )}
                    {!quiet && buttons}
                    {outreach && <Outreach card={outreach} {...cardControls} />}
                </View>
                {quiet && buttons}
                {rule && (
                    <SuggestedRule key={rule.id + rule.status} rule={rule} text={m.text} {...cardControls} />
                )}
            </MessageRow>
        )
    }
    const reconnecting = !!run && !!activity?.reconnecting
    const offered = choices(written, skills)
    const highlighted = Math.min(pointed, offered.length - 1)
    /** Moves through the skills an @ word could mean, picks one or closes the list. */
    function steer(key: string) {
        const step = key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0
        if (step) point((highlighted + step + offered.length) % offered.length)
        else if (key === 'Enter' || key === 'Tab') pick(offered[highlighted])
        else if (key === 'Escape') show(closeList(input.current))
        else return false
        return true
    }
    const onHardwareReturn = React.useEffectEvent((text: string) => {
        if (offered.length && composer.current?.isFocused()) return pick(offered[highlighted])
        if (
            composer.current?.isFocused() &&
            prefs.shortcut !== 'Button' &&
            text === input.current.text &&
            text === draft &&
            enable &&
            !paused &&
            !expandedCall &&
            !options &&
            !actionId &&
            !preview
        )
            send(run ? preferred : undefined)
    })
    useEffect(() => composerReturn((text) => onHardwareReturn(text)), [])
    const other = alternative(preferred)
    const enable =
        !work &&
        !speech.dictating &&
        !botPaused &&
        !paused &&
        !unconfirmed &&
        !(error && (run || activity)) &&
        !loading &&
        !reconnecting &&
        canSend(draft, parts) &&
        !sending &&
        !fileBusy &&
        ready &&
        draftReady
    const approval = !run || reconnecting
        ? undefined
        : activity?.tools.find((tool) => tool.state === 'awaiting_approval')
    const working = run ? activity?.tools.find((tool) => tool.state === 'running') : undefined
    const pose = reconnecting
        ? 'Waiting'
        : approval
          ? 'Waiting'
          : working
            ? 'Tool'
            : run && activity?.text
              ? 'Writing'
              : run
                ? 'Thinking'
                : thread.attention?.failed
                  ? 'Failed'
                  : 'Rest'
    const liveMarks = find.marksFor(liveId)
    const liveReply = !!liveText && (
        <FoundIn marks={liveMarks} place={matchPlace}>
            <View
                testID="live-reply"
                onLayout={(event) => {
                    if (!run) return
                    stream.current = { id: run, height: event.nativeEvent.layout.height }
                    settleStream()
                }}
            >
                {liveMarks?.current && <Ring />}
                <Reply text={liveText} />
            </View>
        </FoundIn>
    )
    const transcript = (
        <>
            {older ? (
                (cursor.current.length > 1 || nextPage) && (
                    <Button
                        title="Newer messages"
                        disabled={loading}
                        press={() =>
                            cursor.current.length > 1
                                ? load(cursor.current.at(-2), 'newer')
                                : load(undefined, 'next')
                        }
                    />
                )
            ) : run ? (
                <View style={s.group}>
                    <View style={s.row}>
                        <Face bot={bot} size={layout.identity} pose={pose}
                            working={!approval && !reconnecting && !work && !expandedCall} />
                        <View style={s.fill} accessibilityLiveRegion="polite">
                            <T kind="name">
                                {reconnecting
                                    ? 'Reconnecting…'
                                    : approval
                                      ? 'Approval needed'
                                      : working?.title || 'Working…'}
                            </T>
                        </View>
                    </View>
                    {liveReply}
                    {activity?.tools.map(tool => {
                        if (tool.card && !messages.some(m => m.cards?.some(card => card.toolCallId === tool.toolCallId)))
                            return <AgentCardView key={tool.toolCallId} card={tool.card} locked="Waiting for the reply to finish" />
                        if (tool.handoff && !messages.some(m => m.handoffs?.some(h => h.source?.call === tool.toolCallId)))
                            return <Delegation key={tool.toolCallId} {...delegation}
                                item={{ ...tool.handoff, source: { run, call: tool.toolCallId } }} />
                        if (tool.lookup && !messages.some(m => m.lookups?.some(item => item.toolCallId === tool.toolCallId)))
                            return <LookupCard key={tool.toolCallId} item={tool.lookup} {...{ request, openPage, openMessage }} />
                        if (proposesSkill(tool.toolName) && (tool.approvalRequestedAt || tool.state === 'awaiting_approval') &&
                            !messages.some(m => m.skillAnswers?.some(answer => answer.toolCallId === tool.toolCallId)))
                            return <SkillProposal key={tool.toolCallId} call={tool.toolCallId} bot={name} request={request}
                                waiting={tool.state === 'awaiting_approval'} openSkill={openSkill} drafts={fixes.drafts} />
                        if (tool.connectOffer
                            && !messages.some(m => m.connectOffers?.some(offer => offer.toolCallId === tool.toolCallId)))
                            return <ConnectCard key={tool.toolCallId} offer={tool.connectOffer} request={request} manage={manage} />
                        if ((tool.toolName === 'tools.propose_connection' || tool.toolName === 'tools_propose_connection')
                            && (tool.state === 'awaiting_approval' || tool.state === 'completed')
                            && !messages.some(m => m.proposals?.some(item => item.toolCallId === tool.toolCallId))) {
                            const proposal = readProposal(tool.arguments)
                            return proposal ? <ProposeCard key={tool.toolCallId} proposal={proposal} bot={name}
                                request={request} manage={manage} waiting={tool.state === 'awaiting_approval'}
                                connection={tool.proposedConnection}
                                answer={(approve: boolean) => control('answer', tool.toolCallId, approve)} /> : null
                        }
                        return null
                    })}
                    {approval && !proposesSkill(approval.toolName)
                        && approval.toolName !== 'tools.propose_connection'
                        && approval.toolName !== 'tools_propose_connection' && (
                        <View style={[s.panel, { backgroundColor: c.panel }]}>
                            <T kind="name">{approval.title}</T>
                            {!!approval.approvalRequestedAt && (
                                <TimestampLabel at={approval.approvalRequestedAt} prefix="Requested " />
                            )}
                            {!!approval.consent && <T>{approval.consent}</T>}
                            {!approval.consent && !!approval.effect && approval.effect !== 'ask' && (
                                <T>{approval.effect}</T>
                            )}
                            <ApprovalDetails key={approval.toolCallId} tool={approval.toolName} raw={approval.arguments} />
                            {approval.canApproveFor15Minutes && (
                                <T kind="sub">The timer covers this action on this computer, across windows. It ends when this run stops or after 15 minutes.</T>
                            )}
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                <Button
                                    title="Deny"
                                    disabled={sending}
                                    press={() => control('answer', approval.toolCallId, false)}
                                />
                                <Button
                                    title="Approve once"
                                    primary
                                    disabled={sending}
                                    press={() => control('answer', approval.toolCallId, true)}
                                />
                                {approval.canApproveFor15Minutes && (
                                    <Button
                                        title="Approve for 15 minutes"
                                        disabled={sending}
                                        press={() => control('answer', approval.toolCallId, true, true)}
                                    />
                                )}
                            </View>
                        </View>
                    )}
                </View>
            ) : liveReply}
            {fixLines(placed.end)}
            {fixes.failed && <FixesUnread retry={fixes.retry} />}
            {dreamLines(dreamt.end)}
            {dreams.failed && <DreamsUnread retry={dreams.retry} />}
            {!!notice && <T kind="sub">{notice}</T>}
        </>
    )
    const { short, inline, maxHeight } = typingLayout(
        viewport.width, viewport.height, !!run || speech.dictating || !!voices?.listen.selected, fontScale,
    )
    const showModel = prefs.statusBar && !!model && !short && !speech.dictating && !run
    const meter = useContextMeter(request, thread.id, prefs.contextRing, !!run)
    const selected = messages.find((v) => v.id === actionId)
    useBackAction(!!preview, () => setPreview(undefined))
    if (preview) return (
        <FilePreview
            file={preview}
            request={request}
            close={() => setPreview(undefined)}
            actions={<ShareFile key={preview.id} file={preview} />}
        />
    )
    const narrow = (viewport.width || width) < 420
    const header = (dial?: React.ReactNode) => (
        <View
            style={[
                s.bar,
                { borderColor: c.line },
                narrow && { gap: layout.tiny, paddingHorizontal: layout.small, minHeight: layout.phoneHeader },
                short && { minHeight: 48, paddingVertical: 0 },
            ]}
        >
            {width < layout.phone && <Button title="Back to chats" icon="‹" press={back} />}
            {width < layout.phone ? (
                <Button title="Jump" press={() => shortcuts.run('jump')} style={{ paddingHorizontal: 0 }}>
                    <Face bot={bot} pose={run ? 'Rest' : pose} size={layout.identity} />
                </Button>
            ) : <Face bot={bot} pose={run ? 'Rest' : pose} size={desktop?.header ?? layout.identity} />}
            <View style={s.fill}>
                <T kind={narrow ? 'name' : 'chatName'} lines={narrow ? 2 : 1}>
                    {name}
                </T>
                {(!quiet || !thread.isMain || thread.isShared || thread.contextFromPosition != null) && <T kind="sub" one>
                    {thread.contextFromPosition != null
                        ? 'Earlier context off'
                        : thread.isShared
                          ? 'Shared chat'
                          : label(thread)}
                </T>}
            </View>
            {dial}
            <Button ref={findButton} title="Find in conversation" disabled={!ready}
                press={() => openFind(() => {
                    focusControl(findButton.current)
                    return true
                })}>
                <Icon name="Search" color={c.sub} />
            </Button>
            {botMenu}
            {!uncertainDecision && <Button
                ref={node => {
                    if (node && returnToReload.current) {
                        returnToReload.current = false
                        focusControl(node)
                    }
                }}
                title="Reload conversation"
                icon="↻"
                press={() => {
                    reloadBots()
                    retryConversation()
                }}
            />}
        </View>
    )
    return (
        <View
            style={s.fill}
            onLayout={(event) => {
                const { width, height } = event.nativeEvent.layout
                setViewport((previous) =>
                    previous.width === width && previous.height === height
                        ? previous
                        : { width, height },
                )
            }}
        >
            {selected && (
                <MessagePanel
                    message={selected}
                    {...{ removed, forked, messages, run, request }}
                    thread={id}
                    close={closeActions}
                    replace={(item) => {
                        setMessages((rows) => rows.map((v) => (v.id === item.id ? item : v)))
                        closeActions()
                    }}
                    changed={(next) => {
                        setActionId(undefined)
                        setUndo(undefined)
                        setNotice('')
                        setActivity(undefined)
                        setRun(next)
                        follow.current = true
                        load(undefined, 'latest')
                    }}
                />
            )}
            {work && <DelegatedWork key={work.target.thread} target={work.target} request={request}
                bot={bots.find(item => item.id === work.target.bot)} close={closeWork}
                outcome={outcome ?? work.outcome} reconnecting={reconnecting} />}
            {options && (
                <Options
                    locked={!!run || messages.some((m) => m.pending) || !ready}
                    {...{ thread, request, updated }}
                    bot={name}
                    close={() => setOptions(false)}
                    changed={setModel}
                />
            )}
            <ConversationCall key={key} thread={id} {...{ request, bot, header }} expand={expandCall} />
            {findShown && (
                <FindBar {...{ store, asked, loading }} within={inFind} bot={name} close={closeFind} choose={chooseMatch}
                    earlier={earlier ? searchEarlier : undefined} />
            )}
            <View
                style={[
                    s.fill,
                    expandedCall && { display: 'none' },
                    { width: '100%', maxWidth, alignSelf: 'center' },
                ]}
            >
                {!ready && (
                    <View style={[s.fill, s.inset]}>
                        {loading && <Pending>Loading conversation…</Pending>}
                    </View>
                )}
                {ready && (
                    <FlatList
                        {...scrolling}
                        testID="chat-history"
                        CellRendererComponent={Cell}
                        initialNumToRender={pageSize}
                        maxToRenderPerBatch={pageSize}
                        accessibilityLabel="Conversation history"
                        ref={list}
                        data={history?.rows ?? visible}
                        renderItem={({ item, index }) => {
                            const group = history?.groups.get(item.id)
                            const position = history?.positions[index] ?? index
                            const day = dayHeading(item.createdAt, visible[position - 1]?.createdAt)
                            const divider = day && <View style={{ paddingVertical: layout.space }}>
                                <T kind="sub" color={c.caption} center>{day}</T>
                            </View>
                            if (!group) return <>{divider}{content(item, position)}{fixLines(placed.after.get(item.id))}{dreamLines(dreamt.after.get(item.id))}</>
                            const calls = group.reduce((sum, m) => sum + m.tools.length, 0)
                            const open = expandedTools === item.id
                            const title = calls + ' tool calls'
                            return (
                                <View>
                                    {divider}
                                    <Button title={title} expanded={open} style={[s.row, {
                                        alignSelf: 'flex-start', paddingHorizontal: layout.small,
                                    }]}
                                        press={() => {
                                            // Following the latest reply doesn't record a manual scroll position.
                                            // Keep its current offset while the disclosure changes height.
                                            if (follow.current && !dragging.current)
                                                offset.current = Math.max(0, bodyHeight.current - listHeight.current)
                                            resizingTools.current = true
                                            expandTools(open ? undefined : item.id)
                                        }}>
                                        <Icon name="Controls" size={layout.smallIcon} color={c.sub} />
                                        <T kind="sub">{title}</T>
                                        <View style={{ transform: [{ rotate: open ? '90deg' : '0deg' }] }}>
                                            <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                                        </View>
                                    </Button>
                                    {open && group.map((m, i) => <View key={m.id}>{content(m, position + i)}</View>)}
                                    {fixLines(placed.after.get(item.id))}
                                    {dreamLines(dreamt.after.get(item.id))}
                                </View>
                            )
                        }}
                        keyExtractor={(item) => item.id}
                        // The row is below everything drawn so far. A place guessed from the average
                        // height can fall short, and the list would then draw nothing new.
                        onScrollToIndexFailed={() => {
                            list.current?.scrollToOffset({
                                offset: Math.max(0, bodyHeight.current - listHeight.current),
                                animated: false,
                            })
                        }}
                        keyboardShouldPersistTaps="handled"
                        keyboardDismissMode="interactive"
                        style={s.fill}
                        contentContainerStyle={{
                            paddingHorizontal: desktop?.inset ?? (width > 620 ? 26 : 16),
                            paddingVertical: short ? 5 : 15,
                            gap: 5,
                        }}
                        removeClippedSubviews={false}
                        onScrollBeginDrag={() => {
                            beginGesture()
                            follow.current = false
                        }}
                        onMomentumScrollBegin={() => {
                            dragging.current = true
                        }}
                        onMomentumScrollEnd={endGesture}
                        onScroll={(e) => {
                            const { contentSize, layoutMeasurement, contentOffset } = e.nativeEvent
                            if (!ready || !layoutMeasurement.height) return
                            // A resize can clamp the old offset to the new bottom before React sees the
                            // new window dimensions. It is not a new scroll choice by the reader.
                            if (
                                dragging.current &&
                                dragWidth.current &&
                                Math.abs(layoutMeasurement.width - dragWidth.current) > 1
                            ) {
                                dragging.current = false
                                return
                            }
                            // Automatic scrolling can reach the new bottom before the first reply
                            // measurement arrives. Only the reader can choose to pass its first line.
                            if (dragging.current || !follow.current)
                                place.heard(contentOffset.y, dragging.current)
                            if (dragging.current) {
                                if (Platform.OS === 'web' || Platform.OS === 'windows') webScroll()
                                if (run) pastStart.current = run
                                const near =
                                    !older &&
                                    isNearEnd(
                                        contentSize.height,
                                        layoutMeasurement.height,
                                        contentOffset.y,
                                    )
                                follow.current = near
                                setAway(!near)
                                if (near && thread.attention?.hasNew && !seen.current) {
                                    seen.current = true
                                    request('seen', { thread: id }).catch(() => {
                                        seen.current = false
                                    })
                                }
                                anchor.current = near
                                    ? undefined
                                    : anchorAt(positions.current, offset.current)
                                if (!match) keepPlace(near)
                            }
                        }}
                        scrollEventThrottle={32}
                        onScrollEndDrag={(e) => {
                            if (!e.nativeEvent.velocity?.y) endGesture()
                        }}
                        onContentSizeChange={(_, height) => {
                            bodyHeight.current = height
                            if (resizingTools.current) {
                                resizingTools.current = false
                                const near = !older && isNearEnd(height, listHeight.current, offset.current)
                                follow.current = near
                                setAway(!near)
                            } else if (!older) settleStream()
                        }}
                        onLayout={(event) => {
                            listWidth.current = event.nativeEvent.layout.width
                            listHeight.current = event.nativeEvent.layout.height
                            restoreLayout()
                        }}
                        ListHeaderComponent={
                            earlier ? (
                                <Button
                                    title="Earlier messages"
                                    disabled={loading}
                                    press={() => finding.open ? searchEarlier() : load(messages[0]?.id, 'older')}
                                />
                            ) : undefined
                        }
                        ListEmptyComponent={
                            ready && !run && !error ? (
                                <View style={[s.center, s.inset]}>
                                    <Face bot={bot} full size={106} />
                                    <T kind="name">{botPaused ? name : 'Start a chat with ' + name}</T>
                                    {starter && !blocked && !draft && !parts.files.length && !parts.quote && !unconfirmed && (
                                        <Button
                                            primary
                                            title={starter.computer ? 'Check installed tools' : 'Plan my day'}
                                            press={tryJob}
                                        />
                                    )}
                                </View>
                            ) : undefined
                        }
                        ListFooterComponent={transcript}
                    />
                )}
                {loading && ready && (
                    <View style={s.center}><Pending>Updating conversation…</Pending></View>
                )}
                {reconnecting && (away || older) && (
                    <View accessibilityLiveRegion="polite">
                        <T kind="sub" center>Reconnecting… You can keep drafting.</T>
                    </View>
                )}
                {replyId ? (
                    <Button
                        title="Back to reply"
                        disabled={loading}
                        press={() => load(undefined, 'quote', { target: replyId })}
                    />
                ) : (away || older) && !unconfirmed && (
                    <Button
                        title="Jump to latest"
                        disabled={loading}
                        press={jump}
                        style={{ alignSelf: 'center', backgroundColor: c.panel, marginVertical: s.bar.gap }}
                    >
                        <View style={s.row}>
                            <View style={{ transform: [{ rotate: '90deg' }] }}>
                                <Icon name="Next" color={c.intent} />
                            </View>
                            <T kind="name" color={c.intent}>Jump to latest</T>
                        </View>
                    </Button>
                )}
                {unconfirmed?.match && !error ? (
                    <View accessibilityRole="alert">
                        <T kind="sub" center>A matching message appeared in the chat.</T>
                        <View style={[s.row, s.center, { flexWrap: 'wrap' }]}>
                            <Button title="Keep draft" press={() => {
                                setUnconfirmed(undefined)
                                composer.current?.focus()
                            }} />
                            {draft === unconfirmed.text && parts === unconfirmed.parts && (
                                <Button title="Clear draft" destructive disabled={fileBusy} press={() => {
                                    if (input.current.text !== unconfirmed.text || attaching.current) return
                                    setUnconfirmed(undefined)
                                    edit(emptyDraft)
                                    saveParts(empty)
                                    composer.current?.focus()
                                }} />
                            )}
                        </View>
                    </View>
                ) : unconfirmed && !loading ? (
                    <View accessibilityRole="alert">
                        <T kind="sub" center color={c.error}>{error || 'Delivery is still unconfirmed.'}</T>
                        <Button title="Check latest messages" press={jump} />
                    </View>
                ) : uncertainDecision ? (
                    <Recovery text={error} action={{ title: 'Reload conversation', press: retryConversation }} />
                ) : !!error && <Problem text={error} retry={retryConversation} />}
                {botPaused && (
                    <View
                        style={{ paddingHorizontal: 16, paddingVertical: 6 }}
                        accessibilityLiveRegion="polite"
                    >
                        <T kind="sub">
                            Bot paused. You can keep drafting. Reload after an admin resumes it.
                        </T>
                    </View>
                )}
                {undo && (
                    <View style={[s.row, { paddingHorizontal: 14, backgroundColor: c.panel }]}>
                        <View style={s.fill}>
                            <T>Message deleted</T>
                        </View>
                        <Button
                            title="Undo deletion"
                            disabled={sending || fileBusy || !!run}
                            press={restore}
                        >
                            <T kind="name" color={c.live}>
                                Undo
                            </T>
                        </Button>
                    </View>
                )}
                {audio.phase === 'idle' && audio.error && (
                    <View style={[s.row, { paddingHorizontal: s.page.padding }]}>
                        <View style={s.fill} accessibilityRole="alert">
                            <T kind="sub" color={c.error}>{audio.error}</T>
                        </View>
                        <SpeechButton title="Dismiss audio error" icon="×" press={() => controls?.stop()} />
                    </View>
                )}
                {!!fileError && (
                    <View style={[s.row, { paddingHorizontal: 14 }]}>
                        <View style={s.fill} accessibilityRole="alert">
                            <T kind="sub" color={c.error}>
                                {fileError}
                            </T>
                        </View>
                        <Button title="Dismiss file error" icon="×" press={() => fileProblem('')} />
                    </View>
                )}
                {percent !== undefined && (
                    <T kind="sub" center>
                        {percent >= 100 ? 'Processing file…' : 'Uploading ' + percent + '%'}
                    </T>
                )}
                {(savingFailed || partsFailed) && (
                    <View accessibilityRole="alert">
                        <T kind="sub" color={c.error} center>
                            Check your draft and files. Changes may be lost if you leave.
                        </T>
                    </View>
                )}
                {outgoing !== undefined && (
                    <View accessibilityLiveRegion="polite" style={{ paddingHorizontal: s.bar.paddingHorizontal }}>
                        <T kind="sub" one center>{outgoing ? 'Sending… ' + outgoing : 'Sending files…'}</T>
                    </View>
                )}
                <View
                    style={{
                        borderRadius: layout.composer,
                        backgroundColor: c.card,
                        borderWidth: layout.line,
                        borderColor: editing ? c.edge : c.line,
                        marginHorizontal: desktop?.inset ?? (width >= layout.phone ? layout.gutter : layout.inset),
                        marginBottom: !short && width >= layout.phone ? layout.section : layout.inset,
                        padding: short ? layout.small : layout.gap,
                    }}
                >
                    {parts.quote && (
                        <View style={s.row}>
                            <View style={{ flex: 1, paddingLeft: 12 }}>
                                <T one kind="sub">
                                    ↳ {parts.quote.text}
                                </T>
                            </View>
                            <Button
                                disabled={sending || fileBusy}
                                title="Remove quote"
                                icon="×"
                                press={() => saveParts({ ...parts, quote: undefined })}
                            />
                        </View>
                    )}
                    {!!parts.files.length && (
                        <FlatList
                            style={{ maxHeight: short ? 48 : 104 }}
                            data={parts.files}
                            keyExtractor={(file) => file.id}
                            renderItem={({ item: file }) => {
                                const staged = previewOf(file)
                                const label = (
                                    <>
                                        <Icon name="File" color={staged ? c.live : c.sub} />
                                        <View style={s.fill}>
                                            <T kind="sub" color={staged ? c.live : c.sub} one>
                                                {file.name}
                                            </T>
                                        </View>
                                    </>
                                )
                                return (
                                    <View style={s.row}>
                                        {staged ? (
                                            <Button
                                                title={'Preview ' + file.name}
                                                press={() => setPreview(staged)}
                                                disabled={sending || fileBusy}
                                                style={[s.row, s.fill]}
                                            >
                                                {label}
                                            </Button>
                                        ) : (
                                            <View style={[s.row, s.fill]}>{label}</View>
                                        )}
                                        <Button
                                            title={'Remove ' + file.name}
                                            icon="×"
                                            disabled={sending || fileBusy}
                                            press={() => attach(file)}
                                        />
                                    </View>
                                )
                            }}
                        />
                    )}
                    {!!offered.length && <ComposerSkills skills={offered} active={highlighted} choose={pick} />}
                    {skillsFailed && written.word && !skills.length && (
                        <T kind="sub">Couldn’t load this bot’s skills. Type @ to try again.</T>
                    )}
                    <View
                        style={
                            inline ? { flexDirection: 'row', alignItems: 'center', gap: 3 } : { gap: 3 }
                        }
                    >
                        <Input
                            ref={composer}
                            testID="chat-composer"
                            onLayout={revealComposerCaret}
                            {...(Platform.OS === 'web' && { numberOfLines: 1 })}
                            onFocus={() => editFocus(true)}
                            onBlur={() => editFocus(false)}
                            label={'Message ' + name}
                            multiline
                            {...composerKeys(prefs.shortcut, () => {
                                if (enable) send(run ? preferred : undefined)
                            }, () => {
                                if (parts.quote && !sending && !fileBusy) saveParts({ ...parts, quote: undefined })
                            }, offered.length ? steer : undefined)}
                            onKeyPress={(event) => {
                                if (Platform.OS !== 'web') return
                                const press = event.nativeEvent as {
                                    key: string
                                    metaKey?: boolean
                                    ctrlKey?: boolean
                                    isComposing?: boolean
                                    keyCode?: number
                                    shiftKey?: boolean
                                    altKey?: boolean
                                    repeat?: boolean
                                }
                                if (offered.length && !press.isComposing && press.keyCode !== 229 &&
                                    !press.metaKey && !press.ctrlKey && !press.altKey && !press.shiftKey && steer(press.key)) {
                                    event.preventDefault()
                                    return
                                }
                                if (
                                    press.key === 'Escape' &&
                                    !press.isComposing &&
                                    parts.quote &&
                                    !sending &&
                                    !fileBusy
                                ) {
                                    event.preventDefault()
                                    saveParts({ ...parts, quote: undefined })
                                    return
                                }
                                if (press.key === 'Escape' && !press.isComposing && finding.open) {
                                    event.preventDefault()
                                    find.close()
                                    return
                                }
                                if (lineGesture(press, prefs.shortcut)) {
                                    event.preventDefault()
                                    startLine()
                                    return
                                }
                                if (!sendGesture(press, prefs.shortcut)) return
                                event.preventDefault()
                                if (!press.repeat && enable) send(run ? preferred : undefined)
                            }}
                            style={[
                                { borderWidth: 0, maxHeight, minHeight: layout.target, paddingHorizontal: layout.gap,
                                    paddingVertical: layout.small, fontSize: layout.chat, textAlignVertical: 'top' },
                                desktop && { fontSize: desktop.reading, lineHeight: desktop.leading },
                                short && { paddingVertical: 5 },
                                inline && { flex: 1 },
                            ]}
                            editable={draftReady}
                            value={draft}
                            onChange={({ nativeEvent }) => typed(nativeEvent.text,
                                !!(nativeEvent as { isComposing?: boolean }).isComposing)}
                            onSelectionChange={({ nativeEvent: { selection } }) => {
                                const next = moveCaret(input.current, selection.start, selection.end)
                                if (next !== input.current) show(next)
                            }}
                            {...(Platform.OS === 'web' ? {
                                'aria-autocomplete': 'list' as const,
                                'aria-controls': offered.length ? skillListId : undefined,
                                'aria-activedescendant': offered[highlighted] && skillOptionId(offered[highlighted]),
                            } : {})}
                        />
                        <View style={[s.row, { gap: 4 }]}>
                            {speech.dictating ? <RecordingBar {...speech} /> : run ? (
                                <>
                                    <Button
                                        title="Stop"
                                        disabled={sending || reconnecting}
                                        press={() => control('stop')}
                                    />
                                    {!inline && <View style={s.fill} />}
                                    {canSend(draft, parts) && (
                                        <>
                                            <Button
                                                title={actionName[other]}
                                                disabled={!enable}
                                                press={() => send(other)}
                                            />
                                            <Button
                                                title={actionName[preferred]}
                                                primary
                                                disabled={!enable}
                                                press={() => send(preferred)}
                                                hold={() => send(other)}
                                            />
                                        </>
                                    )}
                                </>
                            ) : (
                                <>
                                    <Button
                                        title="Attach file"
                                        disabled={!ready || !draftReady || sending || fileBusy}
                                        press={() => attach()}
                                    >
                                        {fileBusy ? (
                                            <ActivityIndicator color={c.live} />
                                        ) : (
                                            <Icon name="Plus" color={c.sub} />
                                        )}
                                    </Button>
                                    {showModel ? (
                                        <Button title={'Chat settings, model ' + model}
                                            press={() => setOptions(true)}
                                            style={[s.row, { flexShrink: 1, paddingHorizontal: layout.small }]}>
                                            <View style={{ flexShrink: 1 }}><T one kind="sub">{model}</T></View>
                                            <View style={{ transform: [{ rotate: '90deg' }] }}>
                                                <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                                            </View>
                                        </Button>
                                    ) : (
                                        <Button title="Chat settings" press={() => setOptions(true)}>
                                            <Icon name="Controls" size={s.sub.lineHeight} color={c.sub} />
                                        </Button>
                                    )}
                                    {width < layout.phone && !inline && (
                                        <Button title="Skills" press={() => openSkill()} style={{ paddingHorizontal: layout.small }} />
                                    )}
                                    <ContextMeter meter={meter} main={thread.isMain} memory={memory} />
                                    {!inline && <View style={s.fill} />}
                                    {voices?.listen.selected && (
                                        <SpeechButton
                                            title="Record a message"
                                            disabled={!ready || !draftReady || sending || fileBusy || paused || audio.phase === 'call'}
                                            press={() => controls?.dictate(request, voices.limits, (text, timedOut) => {
                                                edit(replaceText(input.current, appendTranscript(input.current.text, text)))
                                                if (timedOut) setNotice('Recording reached the time limit. Review the draft before sending.')
                                                composer.current?.focus()
                                            })}
                                        >
                                            <Icon name="Microphone" color={c.ink} />
                                        </SpeechButton>
                                    )}
                                    <Button
                                        title="Send"
                                        icon="↑"
                                        monochrome
                                        primary
                                        disabled={!enable}
                                        press={() => send()}
                                        style={{ borderRadius: layout.target, paddingHorizontal: layout.gap }}
                                    />
                                </>
                            )}
                        </View>
                    </View>
                </View>
            </View>
        </View>
    )
}
