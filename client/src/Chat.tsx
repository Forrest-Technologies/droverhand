import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AppState, FlatList, Keyboard, Platform, View, useWindowDimensions } from 'react-native'
import type { CellRendererProps } from '@react-native/virtualized-lists'
import type { AgentCard, CardAnswer } from './agentCards'
import { useBackAction } from './bridge'
import ChatComposer, { type AttachedDraft, type ComposerHandle, type UnconfirmedSend } from './ChatComposer'
import ChatWork from './ChatWork'
import ChatLiveFooter from './ChatLiveFooter'
import ChatMessageItem, {
    type CardActionState,
    type CardResponseState,
    type MessageItemActions,
} from './ChatMessageItem'
import {
    createScrollController,
    isTouchKeyboardPlatform,
    measureViewport,
    sameViewportMetrics,
    type ViewportMetrics,
} from './chatScroll'
import {
    failure,
    label,
    nextSubscription,
    type Activity,
    type Bot,
    type History,
    type Message,
    type Reaction,
    type Request,
    type StoredFile,
    type Thread,
} from './client'
import type { Draft } from './composerReferences'
import { useContextMeter } from './ContextMeter'
import { Confirmation } from './AutomationControls'
import { Menu, type MenuItem } from './KnowledgePieces'
import ConversationCall from './ConversationCall'
import {
    applyDecision,
    decide,
    decisionFailure,
    outreachFor,
    placeSuggestions,
    refreshDecisions,
    type Decision,
} from './conversationDecisions'
import type { FindRequest } from './conversationFind'
import { workOutcome } from './delegatedProgress'
import { DelegatedWork, type WorkSelection } from './Delegation'
import { focusControl, Pending, Recovery } from './Feedback'
import FilePreview from './FilePreview'
import FindBar from './FindBar'
import { aim, land, type LandingHost } from './findLanding'
import {
    applyPrependAnchor,
    capturePrependAnchor,
    disableScrollAnchoring,
    holdFocus,
    measureMatch,
    watchEscape,
    type MatchPlace,
    type PrependAnchor,
} from './findPlatform'
import type { FindShortcuts } from './findShortcuts'
import { joinPage, refreshCursor, rowAfter, type HistoryCursor } from './historyWindow'
import type { LookupLinks } from './LookupCard'
import { quoteTarget, undoOffer, type Removed, type UndoTurn } from './messageActions'
import MessagePanel from './MessagePanel'
import { messagePreview, toolGroups } from './messageReading'
import Options from './Options'
import { ordered } from './outbox'
import { empty, encode, type Parts } from './parts'
import { anchorAt, isNearEnd, refreshOnReturn, remember, type LineBox, type ReadingPosition } from './reading'
import { answerState } from './richHistory'
import ShareFile from './ShareFile'
import { mentionable, references } from './composerReferences'
import { sameOwnedSend } from './conversationDraft'
import { placeFixes } from './skillProposals'
import { SpeechButton, useChatSpeech } from './SpeechBar'
import { layout, useTheme } from './theme'
import { readingStyle, type ChatPreferences } from './typing'
import { Button, Face, Icon, Problem, s, T } from './ui'
import { NewChatModel } from './ChatsModelSetting'
import type { ChatsModel, NamedModel } from './chatsModel'
import type { ConversationModelOption } from './conversationModel'
import { useConversationFind } from './useConversationFind'
import { useDreams } from './useDreams'
import { useSkillFixes } from './useSkillFixes'

const scrollKeys = ['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End', ' ']

function shown(m: Message) {
    return (
        m.cards?.length ||
        m.handoffs?.length ||
        m.lookups?.length ||
        m.chatNotes?.length ||
        m.connectOffers?.length ||
        m.proposals?.length ||
        m.text ||
        m.links?.length ||
        m.quote ||
        m.files.length ||
        m.tools.length ||
        m.role === 'user' ||
        outreachFor(m) ||
        m.skillAnswers?.length
    )
}

// History has no client request id. A new matching row warrants a review, never automatic deletion.
function appearedInHistory(sent: UnconfirmedSend, rows: Message[]) {
    const ids = sent.parts.files.map(file => file.id)
    const refs = references(sent.parts.skills ?? [])
    return rows.some(row => !sent.previous.has(row.id) && sameOwnedSend(row, sent.text, ids, sent.parts.quote?.id, refs))
}

function sameToolStructure(a: Activity['tools'], b: Activity['tools']) {
    if (a.length !== b.length) return false
    for (let i = 0; i < a.length; i++) {
        if (
            a[i].toolCallId !== b[i].toolCallId ||
            a[i].state !== b[i].state ||
            a[i].arguments !== b[i].arguments ||
            !!a[i].card !== !!b[i].card ||
            !!a[i].handoff !== !!b[i].handoff ||
            a[i].handoff?.outcome !== b[i].handoff?.outcome ||
            !!a[i].lookup !== !!b[i].lookup
        )
            return false
    }
    return true
}

function mergeReplayActivity(previous: Activity | undefined, next: Activity): Activity {
    // A fresh watch can replay the same reply from the beginning after foregrounding.
    return previous &&
        previous.text.length > next.text.length &&
        (!next.message || next.message === previous.message) &&
        previous.text.startsWith(next.text)
        ? { ...next, message: previous.message, text: previous.text }
        : next
}

type Props = {
    starter?: { computer: boolean }
    previewText: (preview: { id: string; text: string } | undefined) => void
    delivery?: import('./ShareReview').DraftDelivery
    reloadBots: () => void
    prefs: ChatPreferences
    widthMenu: React.ReactNode
    change: { history: boolean; reactions: string[] }
    started: (thread: Thread, initial?: UnconfirmedSend | AttachedDraft) => void
    initialSend?: UnconfirmedSend | AttachedDraft
    connect?: () => void
    forked: (thread: Thread) => void
    places: Map<string, ReadingPosition>
    scope: string
    thread: Thread
    focus?: string
    bot?: Bot
    bots: Bot[]
    setBots: (bots: Bot[]) => void
    request: Request
    back: () => void
    botMenu: React.ReactNode | ((extra?: MenuItem[]) => React.ReactNode)
    updated: (t: Thread, started?: number) => void
    inboxVersion?: () => number
    spaceId: string
    openWaiting: () => void
    openBot: (bot: Bot) => void
    openSkill: (id?: string) => void
    openPage: LookupLinks['openPage']
    openKeptPage?: (id: string) => void
    openMessage: LookupLinks['openMessage']
    shortcuts: FindShortcuts
    /** A search result's words and message, to open find on. */
    wanted?: FindRequest
    /** The request has been taken, so coming back later doesn't open find again. */
    took: () => void
    /** Where the bot's memory is set up, for the link beside what fills its context. */
    memory?: { title: string; open: () => void }
    manage?: boolean
    chooseImageReader?: () => void
    boardsAllowed?: boolean
}

export default function Chat({
    starter,
    previewText,
    delivery,
    reloadBots,
    prefs,
    widthMenu,
    change,
    forked,
    started,
    initialSend,
    connect,
    places,
    scope,
    thread,
    focus,
    bot,
    bots,
    setBots,
    request,
    back,
    botMenu,
    updated,
    inboxVersion,
    openSkill,
    openBot,
    openWaiting,
    spaceId,
    openPage,
    openKeptPage,
    openMessage,
    shortcuts,
    wanted,
    took,
    memory,
    manage = false,
    chooseImageReader,
    boardsAllowed = false,
}: Props) {
    const c = useTheme()
    const boards = boardsAllowed
    const [filing, setFiling] = useState<'capture' | 'project'>()
    const { width, fontScale } = useWindowDimensions()
    const { scrolling: reading } = prefs
    const desktop = c.desktop
    const touchMobile = isTouchKeyboardPlatform(
        Platform.OS,
        Platform.OS === 'ios' ? Platform.isMacCatalyst : false,
    )
    const dismissKeyboard = useCallback(() => {
        if (touchMobile) Keyboard.dismiss()
    }, [touchMobile])

    const quiet = !!(c.quiet && prefs.layout === 'Theme')
    const { document, maxWidth } = readingStyle(prefs, c.document, desktop)
    const measure =
        !c.quiet && desktop && c.type && prefs.width === 'Standard'
            ? Math.round(c.type.measure * c.type.reading.fontSize * 0.62)
            : undefined

    const id = thread.id
    const key = scope + id
    const name = !id ? 'Start a chat' : bot?.name ?? label(thread)
    const made = useRef<Thread | undefined>(undefined)
    // A new chat has no server record yet, so the model chosen for it waits here.
    const [firstModel, setFirstModel] = useState<ConversationModelOption>()
    const [newChat, setNewChat] = useState<NamedModel>()
    const startChat = useCallback(async () => {
        if (made.current) return made.current
        const created = await request<Thread>('startChat')
        made.current = created
        if (firstModel) {
            try {
                await request('choose', {
                    thread: created.id, model: firstModel.model, connection: firstModel.connectionId,
                })
            } catch (error) {
                // The first message must not go to a model the person did not choose.
                await discardEmpty().catch(() => {})
                throw error
            }
        }
        return created
    }, [request, firstModel])
    async function discardEmpty() {
        if (!made.current) return
        const created = made.current
        made.current = undefined
        await request('deleteSide', { thread: created.id, onlyIfEmpty: true })
    }
    const [deleting, setDeleting] = useState(false)
    const [removing, setRemoving] = useState(false)
    const [deleteError, setDeleteError] = useState('')
    async function deleteChat() {
        setRemoving(true)
        try {
            await ordered(key, async () => {
                await request('deleteSide', { thread: id })
                await Promise.allSettled(['saveDraft', 'saveParts'].map(action => request(action, { thread: id, text: '' })))
            })
            if (live.current) back()
        } catch (e) {
            setDeleteError(failure(e))
            setRemoving(false)
        }
    }

    const [messages, setMessages] = useState<Message[]>([])
    const messagesRef = useRef(messages)
    messagesRef.current = messages
    const [run, setRun] = useState(thread.activeRunId)
    const [activity, setActivity] = useState<Activity>()
    const activityRef = useRef(activity)
    activityRef.current = activity
    const [sending, setSending] = useState(false)
    const [ready, setReady] = useState(false)
    const [draftReady, setDraftReady] = useState(false)
    const [hasDraft, setHasDraft] = useState(false)
    const [fileBusy, setFileBusy] = useState(false)
    const [unconfirmed, setUnconfirmed] = useState<UnconfirmedSend | undefined>(
        initialSend && 'previous' in initialSend ? initialSend : undefined,
    )
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')
    const [nextPage, setNextPage] = useState<string>()
    const [pageSize, setPageSize] = useState(0)
    const [earlier, setEarlier] = useState(false)
    const [loadingEarlier, setLoadingEarlier] = useState(false)
    const [earlierError, setEarlierError] = useState('')
    const [loading, setLoading] = useState(false)
    const [away, setAway] = useState(false)
    const [undo, setUndo] = useState<UndoTurn & { below?: string }>()
    useEffect(() => {
        if (!undo) return
        const timer = setTimeout(() => setUndo(undefined), Math.max(0, undo.until - Date.now()))
        return () => clearTimeout(timer)
    }, [undo])

    const [options, setOptions] = useState(false)
    const [model, setModel] = useState('')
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

    const [refusals, setRefusals] = useState(() => new Map<string, string>())
    const [response, setResponse] = useState<CardResponseState>()
    const [expandedTools, expandTools] = useState<string>()
    const resizingTools = useRef(false)
    const [actionId, setActionId] = useState<string>()
    const returnAction = useRef<string | undefined>(undefined)
    function closeActions() {
        returnAction.current = actionId
        setActionId(undefined)
    }
    const [replyId, returnTo] = useState<string>()
    const [match, setMatch] = useState(focus)
    const draftReadyRef = useRef(false)
    const bookmark = useRef(focus ? undefined : places.get(thread.id))
    const positions = useRef(new Map<string, LineBox>())
    const seen = useRef(false)
    const botPaused = bot?.status === 'paused'
    const [paused, pause] = useState(AppState.currentState === 'background')
    const live = useRef(true)
    const counter = useRef(0)
    const pending = useRef(false)
    const loadingEarlierRef = useRef(false)
    const earlierGen = useRef(0)
    const earlierButtonActivated = useRef(false)
    const earlierButtonRef = useRef<React.ComponentRef<typeof View>>(null)
    const rowsRef = useRef<Message[]>([])
    const prependRef = useRef<PrependAnchor | undefined>(undefined)
    const [prependSeq, setPrependSeq] = useState(0)
    const list = useRef<FlatList<Message>>(null)
    const composerRef = useRef<ComposerHandle>(null)
    const footerHeight = useRef(0)
    const stream = useRef<{ id: string; y: number; height: number } | undefined>(undefined)
    const pastStart = useRef<string | undefined>(undefined)
    const landing = useRef<(() => void) | undefined>(undefined)
    const matchPlace = useRef<MatchPlace>(undefined)

    const { store, find, shown: finding } = useConversationFind(name)
    const found = finding.matches[finding.index]
    const speech = useChatSpeech(request, key, reconnect)
    const { state: audio, controls, options: voices } = speech

    // Quantize viewport dimensions into coarse layout flags so keyboard animations don't re-render per pixel.
    const viewportSize = useRef({ width: 0, height: 0 })
    const runningOrVoice = !!run || speech.dictating || !!voices?.listen.selected
    const [metrics, setMetrics] = useState<ViewportMetrics>(() =>
        measureViewport(0, 0, runningOrVoice, fontScale, width, desktop?.column),
    )
    useEffect(() => {
        const next = measureViewport(
            viewportSize.current.width,
            viewportSize.current.height,
            runningOrVoice,
            fontScale,
            width,
            desktop?.column,
        )
        setMetrics((previous) => (sameViewportMetrics(previous, next) ? previous : next))
    }, [runningOrVoice, fontScale, width, desktop?.column])
    const { short, inline, maxHeight, narrow } = metrics

    React.useLayoutEffect(() => {
        if (options || actionId || preview || work) controls?.stop()
    }, [controls, options, actionId, preview, work])

    useEffect(() => {
        let active = true
        if (!id) {
            // Without an answer the chat still starts, on the model the server has for it.
            request<ChatsModel>('chatsModel').then(({ current }) => {
                if (active) setNewChat(current ?? undefined)
            }, () => {})
            return () => { active = false }
        }
        if (!prefs.statusBar) return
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

    const older = !!match
    const reconnecting = !!run && !!activity?.reconnecting
    const approval =
        !run || reconnecting
            ? undefined
            : activity?.tools.find((tool) => tool.state === 'awaiting_approval')

    const settleRef = useRef<() => void>(() => {})
    const prependSettledRef = useRef<() => void>(() => {})
    const scrollRef = useRef<ReturnType<typeof createScrollController> | undefined>(undefined)
    if (!scrollRef.current) {
        scrollRef.current = createScrollController(
            {
                frame: (fn) => {
                    const frame = requestAnimationFrame(fn)
                    return () => cancelAnimationFrame(frame)
                },
                after: (ms, fn) => {
                    const timer = setTimeout(fn, ms)
                    return () => clearTimeout(timer)
                },
                scrollToEnd: () => {
                    const native = list.current?.getScrollResponder() as
                        | { scrollToEnd(options: { animated: boolean }): void }
                        | null
                        | undefined
                    if (native) native.scrollToEnd({ animated: false })
                    else list.current?.scrollToEnd({ animated: false })
                },
                scrollToOffset: (y) => {
                    list.current?.scrollToOffset({ offset: y, animated: false })
                },
                onInterrupt: () => {
                    landing.current?.()
                    landing.current = undefined
                },
                onSettleNeeded: () => settleRef.current(),
                onPrependSettled: () => prependSettledRef.current(),
            },
            !focus && !bookmark.current,
        )
    }
    const scroll = scrollRef.current

    const settleStream = useCallback(() => {
        scroll.settle({
            older,
            run,
            reply: stream.current,
            footerHeight: footerHeight.current,
            pastStart: pastStart.current,
            reading,
            approval: !!approval,
            paddingBottom: short ? 5 : 15,
            onPastStart: (value) => {
                pastStart.current = value
            },
            onAway: setAway,
        })
    }, [scroll, older, run, reading, approval, short])

    settleRef.current = settleStream

    useEffect(
        () => () => {
            scroll.dispose()
            landing.current?.()
        },
        [scroll],
    )

    React.useLayoutEffect(() => {
        scroll.resetWidthGesture()
    }, [width, scroll])

    const scrolling = useMemo(
        () =>
            Platform.OS === 'web'
                ? {
                      tabIndex: 0 as const,
                      onWheel: () => scroll.webGesture(),
                      onTouchMove: () => scroll.webGesture(),
                      onPointerMove: (e: { nativeEvent: { buttons: number } }) => {
                          if (e.nativeEvent.buttons === 1) scroll.webGesture()
                      },
                      onKeyDown: (e: { nativeEvent: { key: string } }) => {
                          if (scrollKeys.includes(e.nativeEvent.key)) scroll.webGesture()
                      },
                  }
                : Platform.OS === 'windows'
                  ? {
                        // Dragging the scroll bar moves the mouse with its button down.
                        onPointerMove: (e: { nativeEvent: { buttons: number } }) => {
                            if (e.nativeEvent.buttons === 1) scroll.webGesture()
                        },
                        onKeyDown: (e: { nativeEvent: { key: string } }) => {
                            if (scrollKeys.includes(e.nativeEvent.key)) scroll.webGesture()
                        },
                    }
                  : {},
        [scroll],
    )

    function resetEarlierLoad() {
        earlierGen.current++
        loadingEarlierRef.current = false
        setLoadingEarlier(false)
        setEarlierError('')
        earlierButtonActivated.current = false
        prependRef.current = undefined
        scroll.cancelPrepend()
    }

    function latest() {
        resetEarlierLoad()
        setAway(false)
        remember(places, id, undefined)
        scroll.latest()
    }

    function jump() {
        if (loading) return
        dismissKeyboard()
        focusControl(list.current?.getNativeScrollRef() ?? null)
        pastStart.current = run
        if (older || unconfirmed) {
            void load('latest')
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

    const Cell = useMemo(
        () =>
            function MessageCell({
                item,
                style,
                children,
                onLayout,
                onFocusCapture,
            }: CellRendererProps<Message>) {
                useEffect(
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
                            scroll.onCellLayout(item.id, { y, height })
                        }}
                    >
                        {children}
                    </View>
                )
            },
        [scroll],
    )

    const [cardAction, setCardAction] = useState<CardActionState>()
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
        if (!refreshCards || loading || loadingEarlier || sending || paused) return
        setRefreshCards(false)
        void load('cards', undefined, rowAfter(messages, cardAction?.id))
    }, [refreshCards, loading, loadingEarlier, sending, paused])

    async function chooseCard(message: Message, intent: Decision) {
        if (answering.current !== undefined || pending.current || loading || !live.current) return
        dismissKeyboard()
        answering.current = 'writing'
        const revision = counter.current
        setCardAction({
            id: message.id,
            busy: intent.action === 'open' ? 'Opening side chat…' : 'Saving…',
        })
        try {
            const result = await decide(request, thread, message, intent)
            if (!live.current) return
            if ('thread' in result) {
                if (counter.current !== revision) throw new Error('The conversation changed.')
                forked(result.thread)
            } else {
                setMessages((rows) => rows.map((row) => applyDecision(row, message, result)))
                if (
                    'reload' in result ||
                    message.outreach?.kind === 'draft_ready' ||
                    revision !== counter.current ||
                    readingHistory.current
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

    async function loadEarlier() {
        if (!id || !ready || !earlier || loadingEarlierRef.current || loading || paused) return
        const first = messagesRef.current.find((row) => !row.pending)
        if (!first) return
        if (scroll.following) {
            scroll.setFollowing(false)
            setAway(true)
        }
        const gen = earlierGen.current
        loadingEarlierRef.current = true
        setLoadingEarlier(true)
        setEarlierError('')
        try {
            let before = first.id
            let page: History | undefined
            for (let attempt = 0; attempt < 4; attempt++) {
                try {
                    page = await request<History>('history', { thread: id, before, exchanges: true })
                    break
                } catch (e) {
                    if ((e as { status?: number })?.status !== 404 || attempt === 3) throw e
                    if (!live.current || earlierGen.current !== gen) return
                    const placed = messagesRef.current.filter((row) => !row.pending)
                    const at = placed.findIndex((row) => row.id === before)
                    const fallback = at >= 0 ? placed[at + 1]?.id : placed[0]?.id
                    if (!fallback) throw e
                    before = fallback
                }
            }
            if (!page || !live.current || earlierGen.current !== gen) return
            if (!page.messages.length) {
                setEarlier(false)
                return
            }
            const beforeIdx = messagesRef.current.findIndex((row) => row.id === before)
            if (beforeIdx < 0) return
            const evicted =
                beforeIdx > 0
                    ? new Set(messagesRef.current.slice(0, beforeIdx).map((row) => row.id))
                    : undefined
            const fallbackRow =
                rowsRef.current.find((row) => !evicted?.has(row.id))?.id ?? before

            if (Platform.OS === 'web') {
                const anchor = capturePrependAnchor(scroller(), fallbackRow, evicted)
                if (anchor) {
                    prependRef.current = anchor
                    scroll.beginPrepend()
                    setPrependSeq((seq) => seq + 1)
                }
            } else if (Platform.OS === 'ios' || Platform.OS === 'android') {
                scroll.beginPrepend()
            } else {
                const anchorId =
                    scroll.anchor?.id && !evicted?.has(scroll.anchor.id)
                        ? scroll.anchor.id
                        : fallbackRow
                const box = positions.current.get(anchorId)
                scroll.beginPrepend({
                    row: anchorId,
                    y: box?.y,
                    bodyHeight: scroll.bodyHeight,
                })
            }

            if (finding.open) find.more()
            setMessages((heldRows) => joinPage(heldRows, page.messages, before))
            setEarlier(page.hasEarlier)
        } catch (e) {
            if (!live.current || earlierGen.current !== gen) return
            setEarlierError(failure(e))
        } finally {
            if (earlierGen.current === gen) {
                loadingEarlierRef.current = false
                setLoadingEarlier(false)
            }
        }
    }

    // Restore keyboard focus cleanly after the fallback "Earlier messages" button finishes loading.
    const restoreEarlierFocus = React.useEffectEvent(() => {
        if (loadingEarlier || !earlierButtonActivated.current) return
        earlierButtonActivated.current = false
        focusControl(
            (!earlierError && earlier ? earlierButtonRef.current : null) ??
                list.current?.getNativeScrollRef() ??
                null,
        )
    })
    useEffect(() => restoreEarlierFocus(), [loadingEarlier])

    async function load(
        mode: 'refresh' | 'latest' | 'signal' | 'cards' | 'next' | 'quote' = 'refresh',
        link?: { target: string; reply?: string },
        below?: string,
    ) {
        if (!id) {
            setReady(true)
            return
        }
        if (mode === 'latest' || mode === 'next' || mode === 'quote' || link) {
            resetEarlierLoad()
        }
        const revision = ++counter.current
        readingHistory.current = true
        if (mode !== 'signal' && mode !== 'cards') {
            setLoading(true)
            setError('')
            if (mode === 'refresh') setEarlierError('')
        }
        try {
            const around = link
                ? link.target
                : mode === 'next'
                  ? nextPage
                  : mode === 'latest' || ready
                    ? undefined
                    : match
            // While reading, a sliding newest page can evict the row that holds our place. What is held
            // stays, and only its last page is read again.
            const holds =
                (find.view.open || !!match || !scroll.following || loadingEarlierRef.current) &&
                !around &&
                (mode === 'refresh' || mode === 'signal' || mode === 'cards')
            let at: HistoryCursor = !holds
                ? {}
                : messagesRef.current.length
                  ? refreshCursor(messagesRef.current, pageSize, below)
                  : { from: bookmark.current?.first }
            let page: History
            const started = inboxVersion?.()
            try {
                page = await request<History>('history', { thread: id, around, ...at, exchanges: true })
            } catch (e) {
                if (!(at.from || at.before) || (e as { status?: number })?.status !== 404)
                    throw e
                if (!live.current || revision !== counter.current) return
                at = {}
                page = await request<History>('history', { thread: id, exchanges: true })
            }
            if (!live.current || revision !== counter.current) return
            const heldNow = messagesRef.current
            const rows = holds ? joinPage(heldNow, page.messages, at.before) : page.messages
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
                setMessages((heldRows) =>
                    refreshDecisions(heldRows, joinPage(heldRows, page.messages, at.before)),
                )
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
            } else if (mode === 'latest' || mode === 'next') returnTo(undefined)
            if (mode === 'next' || link) {
                scroll.setReading(0)
                setMatch(around)
            }
            if (mode === 'latest') {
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
            updated(page.summary, started)
            if (holds && match && !rows.some((row) => row.id === match)) setMatch(undefined)
            setMessages((heldRows) => (holds ? joinPage(heldRows, page.messages, at.before) : page.messages))
            setResponse((current) => (current?.busy ? current : undefined))
            if (!page.summary.activeRunId || page.summary.activeRunId !== run) setActivity(undefined)
            setRun(page.summary.activeRunId ?? undefined)
            // Rows kept above the page that was read say nothing new about what comes before them.
            if (
                !loadingEarlierRef.current &&
                (!holds || rows[0]?.id !== heldNow[0]?.id || rows[0]?.id === page.messages[0]?.id)
            )
                setEarlier(page.hasEarlier)
            setNextPage(page.next)
            setPageSize(page.pageSize)
            setReady(true)
            if (!around && scroll.following && page.summary.attention?.hasNew) {
                seen.current = true
                request('seen', { thread: id }).catch(() => {
                    seen.current = false
                })
            }
            if (page.summary.attention?.failed) setNotice('The last run failed.')
            const saved = bookmark.current
            bookmark.current = undefined
            if (saved) {
                const restored = scroll.restoreBookmark(
                    saved,
                    page.messages[0]?.id,
                    width,
                    !!saved.anchor && page.messages.some((m) => m.id === saved.anchor?.id),
                )
                if (restored !== 'none') setAway(true)
                else latest()
            } else if (around && (!ready || link || mode === 'next')) {
                const index = page.messages.filter(shown).findIndex((m) => m.id === around)
                if (index >= 0) {
                    scroll.suppressAutoLoad(400)
                    requestAnimationFrame(() =>
                        list.current?.scrollToIndex({ index, viewPosition: 0.35, animated: false }),
                    )
                } else setNotice('This message is no longer visible.')
            } else if (!around && scroll.following && mode !== 'latest') settleStream()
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

    // Start history fetch immediately on mount (in parallel with ChatComposer's draft/parts read).
    useEffect(() => {
        live.current = true
        resetEarlierLoad()
        void load()
        return () => {
            live.current = false
            counter.current++
            earlierGen.current++
            loadingEarlierRef.current = false
            prependRef.current = undefined
        }
    }, [id])

    const lastChange = useRef(change)
    const reactionReads = useRef(new Map<string, number>())
    const applyChange = React.useEffectEvent(() => {
        if (change.history) {
            if (!pending.current && !error) void load('signal')
            return
        }
        for (const messageId of change.reactions) {
            if (!messages.some((row) => row.id === messageId)) continue
            const reads = reactionReads.current
            const seq = (reads.get(messageId) ?? 0) + 1
            reads.set(messageId, seq)
            request<Reaction[]>('reactions', { thread: id, message: messageId })
                .then((listReactions) => {
                    if (live.current && reads.get(messageId) === seq)
                        setMessages((rows) =>
                            rows.map((row) =>
                                row.id === messageId ? { ...row, reactions: listReactions } : row,
                            ),
                        )
                })
                .catch(() => {
                    if (live.current)
                        setNotice('Reactions may be out of date. Reload this chat to check.')
                })
                .finally(() => {
                    if (reads.get(messageId) === seq) reads.delete(messageId)
                })
        }
    })
    useEffect(() => {
        // A child may finish during the initial read or a send. Keep the invalidation until it can be read.
        if (lastChange.current === change || !ready || paused || loading || loadingEarlier || sending) return
        lastChange.current = change
        applyChange()
    }, [change, ready, paused, loading, loadingEarlier, sending])

    const onReturn = React.useEffectEvent(() => {
        if (refreshOnReturn('background', 'active', draftReadyRef.current, pending.current))
            void load()
    })
    const onBackground = React.useEffectEvent(() => {
        resetEarlierLoad()
    })
    useEffect(() => {
        let background = AppState.currentState === 'background'
        const observation = AppState.addEventListener('change', (next) => {
            if (next === 'background') {
                background = true
                pause(true)
                onBackground()
            } else if (next === 'active' && background) {
                background = false
                pause(false)
                onReturn()
            }
        })
        return () => observation.remove()
    }, [])

    // Navigation and scrolling can change while a subscription is open.
    const refreshAfterRun = React.useEffectEvent(() => load())
    useEffect(() => {
        if (paused || !run) return
        let watching = true
        const subscription = nextSubscription()
        let latestActivity: Activity | undefined
        let committedActivity: Activity | undefined
        let flushHandle: ReturnType<typeof setTimeout> | undefined

        function flush() {
            if (flushHandle !== undefined) {
                clearTimeout(flushHandle)
                flushHandle = undefined
            }
            if (!watching || !latestActivity) return
            const next = latestActivity
            committedActivity = next
            setActivity((previous) => mergeReplayActivity(previous, next))
        }

        request<{ status: string; reason?: string }>(
            'watch',
            { thread: id, run, subscription },
            (next) => {
                if (!watching || 'kind' in next) return
                const base = latestActivity ?? committedActivity ?? activityRef.current
                const merged = mergeReplayActivity(base, next)
                const structural =
                    !committedActivity ||
                    committedActivity.status !== merged.status ||
                    committedActivity.reconnecting !== merged.reconnecting ||
                    committedActivity.ruleSuggestion?.suggestionId !== merged.ruleSuggestion?.suggestionId ||
                    !sameToolStructure(committedActivity.tools, merged.tools)
                latestActivity = merged
                if (structural) {
                    flush()
                    return
                }
                if (flushHandle === undefined) {
                    flushHandle = setTimeout(flush, 16)
                }
            },
        )
            .then((end) => {
                if (!watching) return
                flush()
                // Retain the text until history replaces it, but stop offering actions on the ended run.
                setRun(undefined)
                setNotice(
                    end.status === 'failed'
                        ? end.reason || 'The run failed.'
                        : end.status === 'cancelled'
                          ? 'Stopped.'
                          : '',
                )
                void refreshAfterRun()
            })
            .catch((e) => {
                if (watching) {
                    flush()
                    setError(failure(e))
                }
            })
        return () => {
            watching = false
            if (flushHandle !== undefined) clearTimeout(flushHandle)
            request('unwatch', { run, subscription }).catch(() => {})
        }
    }, [run, reconnect, paused])

    function tryJob() {
        if (blocked || hasDraft || unconfirmed) return
        const job = starter?.computer
            ? 'Check which tools are installed on your computer. Tell me what you found and suggest one task you can do with them.'
            : 'Help me plan my day. Ask about my priorities and deadlines, then suggest what to do first.'
        composerRef.current?.replaceWith(job)
    }

    const handleSend = useCallback(
        async (
            sent: Draft,
            currentParts: Parts,
            busy: 'queue' | 'steer' | undefined,
            onSettled: (accepted: boolean) => { text: string; parts: Parts; marks: Draft['marks'] },
            onSaveResults: (draftOk: boolean, partsOk: boolean) => void,
        ) => {
            if (pending.current) return
            pending.current = true
            setSending(true)
            setError('')
            setNotice('')
            resetEarlierLoad()
            try {
                const result = await ordered(key, async () => {
                    let accepted = false
                    let target = id
                    try {
                        if (!target) target = (await startChat()).id
                        const response = await request<{ message: Message; run: string }>('send', {
                            thread: target,
                            text: sent.text,
                            skills: sent.marks,
                            run,
                            busy,
                            files: currentParts.files.map((f) => f.id),
                            quote: currentParts.quote?.id,
                        })
                        accepted = true
                        return response
                    } finally {
                        const settled = onSettled(accepted)
                        // Preserve the original draft on disk until the server acknowledges the turn.
                        const saves = await Promise.allSettled(target ? [
                            request('saveDraft', { thread: target, text: settled.text }),
                            request('saveParts', {
                                thread: target,
                                text: encode({ ...settled.parts, skills: settled.marks }),
                            }),
                        ] : [])
                        if (saves.length === 2) onSaveResults(
                            saves[0]?.status === 'fulfilled',
                            saves[1]?.status === 'fulfilled',
                        )
                    }
                })
                if (!live.current) return
                if (made.current) {
                    started({ ...made.current, activeRunId: result.run })
                    return
                }
                if (match || messagesRef.current.length >= pageSize)
                    await load('latest')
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
                if (!id && !made.current) {
                    setError(status === 409 ? 'Connect a model first.' : failure(e))
                } else if (status && status >= 400 && status < 500 && status !== 408) {
                    setError(failure(e))
                    if (status === 400 && sent.marks.some(mark => mark.kind === 'bot')) reloadBots()
                    if (made.current) {
                        try {
                            await discardEmpty()
                        } catch {
                            setError(failure(e) + ' Check your chats before trying again.')
                        }
                    }
                } else {
                    const uncertain = {
                        text: sent.text,
                        parts: { ...currentParts, skills: sent.marks },
                        previous: new Set(messagesRef.current.map((row) => row.id)),
                    }
                    if (made.current && live.current) {
                        started(made.current, uncertain)
                        return
                    }
                    setUnconfirmed(uncertain)
                    setError('Couldn’t confirm delivery. Check the latest messages before sending again.')
                }
            } finally {
                pending.current = false
                setSending(false)
            }
        },
        [key, id, request, run, match, pageSize, startChat, started],
    )

    function removed(result: Removed) {
        if (!actionId) return
        const offer = undoOffer(actionId, result, Date.now())
        const first = messages.findIndex((row) => result.ids.includes(row.id))
        const below = messages
            .slice(first)
            .find((row) => !row.pending && !result.ids.includes(row.id))?.id
        setUndo(offer && { ...offer, below })
        setNotice(offer ? '' : 'Message removed.')
        composerRef.current?.clearQuoteIfIn(result.ids)
        setMessages((rows) => rows.filter((row) => !result.ids.includes(row.id)))
        setActionId(undefined)
        scroll.suppressAutoLoad(300)
        resetEarlierLoad()
        if (match && result.ids.includes(match)) void load('latest')
        else void load()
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
            resetEarlierLoad()
            await load('refresh', undefined, undo.below)
        } catch (e) {
            setError(failure(e))
        } finally {
            pending.current = false
            setSending(false)
        }
    }

    async function control(
        action: string,
        call?: string,
        approve?: boolean,
        approveFor15Minutes?: boolean,
        always?: boolean,
    ) {
        if (sending) return
        dismissKeyboard()
        setSending(true)
        setError('')
        try {
            await request(action, {
                thread: id,
                run,
                call,
                approve,
                ...(always ? { always } : {}),
                ...(approveFor15Minutes ? { approveFor15Minutes } : {}),
            })
        } catch (e) {
            setError(failure(e))
        } finally {
            setSending(false)
        }
    }

    const uncertainDecision = !!error && typeof answering.current === 'number'
    const returnToReload = useRef(false)
    function retryConversation() {
        returnToReload.current = uncertainDecision
        if (unconfirmed) jump()
        else void load()
        setReconnect((v) => v + 1)
    }

    const blocked =
        !!work ||
        !!error ||
        loading ||
        sending ||
        paused ||
        botPaused ||
        !!run ||
        fileBusy ||
        !ready ||
        !draftReady ||
        speech.dictating ||
        answering.current !== undefined

    async function answerCard(message: Message, card: AgentCard, answer: CardAnswer) {
        const call = card.toolCallId
        if (
            blocked ||
            refusals.has(call) ||
            !live.current ||
            pending.current ||
            answer.toolCallId !== call ||
            !message.cards?.includes(card) ||
            answerState(messages, message, card, older)
        )
            return
        dismissKeyboard()
        pending.current = true
        setSending(true)
        setResponse({ call, busy: true })
        try {
            const result = await request<{ message: Message; run: string }>('send', {
                thread: id,
                answer,
            })
            if (!live.current) return
            setResponse({ call, locked: 'Answered' })
            setMessages((rows) => [...rows.filter((row) => row.id !== result.message.id), result.message])
            setUndo(undefined)
            setRun(result.run)
            latest()
        } catch (reason) {
            if (!live.current) return
            const status = (reason as { status?: number })?.status
            if (status === 400) setResponse({ call, error: 'Check your answer and try again.' })
            else if (status === 403 || status === 404 || status === 409) {
                const text =
                    status === 403
                        ? 'You can’t answer this card.'
                        : status === 404
                          ? 'This card is unavailable.'
                          : 'This card is no longer open.'
                setRefusals((previous) => new Map(previous).set(call, text))
                setResponse(undefined)
                if (status === 409) await load('latest')
            } else {
                // A dropped response may hide a successful write. Check without repeating the POST.
                setResponse({ call, locked: 'Check the conversation before answering again.' })
                await load('latest')
                if (live.current) setNotice('Couldn’t confirm the answer. Check the conversation.')
            }
        } finally {
            pending.current = false
            setSending(false)
        }
    }

    const fixes = useSkillFixes(request, id, change, !!run || !!thread.isYours)
    const dreams = useDreams(
        request,
        thread.isMain && !thread.isShared ? thread.botId : undefined,
        change,
    )

    // Memoize transcript projections so unrelated state changes keep FlatList data referentially stable.
    const visible = useMemo(() => messages.filter(shown), [messages])
    const excerpt =
        c.quiet && width >= layout.phone && !older && !match && !error
            ? messagePreview(visible.at(-1))
            : undefined
    useEffect(() => {
        previewText(excerpt ? { id, text: excerpt } : undefined)
        return () => previewText(undefined)
    }, [id, excerpt, previewText])

    // Search and quote destinations use their ungrouped message indices.
    const history = useMemo(() => (match ? undefined : toolGroups(visible, run)), [match, visible, run])
    const rows = history?.rows ?? visible
    rowsRef.current = rows
    const placed = useMemo(() => placeFixes(fixes.shown, rows, !older), [fixes.shown, rows, older])
    const dreamt = useMemo(() => placeFixes(dreams.shown, rows, !older), [dreams.shown, rows, older])
    const placedRules = useMemo(
        () => placeSuggestions(rows, thread, older ? undefined : run),
        [rows, thread, older, run],
    )

    const liveId = activity?.message ?? run ?? 'live'
    const liveText = older || visible.some((m) => m.id === liveId) ? '' : activity?.text ?? ''

    // Defer cards persisted during an active run while its reply text is still streaming below them.
    const deferredRunCardIds = useMemo(() => {
        const ids = new Set<string>()
        if (older || !run || !liveText) return ids
        for (let i = visible.length - 1; i >= 0; i--) {
            const m = visible[i]
            if (m.role === 'user') break
            if (m.runId === run && m.cards?.length) ids.add(m.id)
        }
        return ids
    }, [older, run, liveText, visible])

    const deferredCards = useMemo(() => {
        if (!deferredRunCardIds.size) return []
        const listCards: AgentCard[] = []
        for (const m of visible) {
            if (deferredRunCardIds.has(m.id) && m.cards) listCards.push(...m.cards)
        }
        return listCards
    }, [deferredRunCardIds, visible])

    // Compute per-message card lock labels only for messages that actually carry cards.
    const cardLocksByMessage = useMemo(() => {
        const map = new Map<string, (string | undefined)[]>()
        for (const m of messages) {
            if (!m.cards?.length) continue
            map.set(
                m.id,
                m.cards.map((card) => {
                    const state = response?.call === card.toolCallId ? response : undefined
                    return (
                        answerState(messages, m, card, older) ??
                        refusals.get(card.toolCallId) ??
                        state?.locked
                    )
                }),
            )
        }
        return map
    }, [messages, older, refusals, response])

    // What is on screen is what find reads: the messages shown, then the reply being written.
    const searched = useMemo<Message[]>(
        () =>
            liveText
                ? [
                      ...visible,
                      {
                          id: liveId,
                          role: 'assistant',
                          text: liveText,
                          createdAt: '',
                          files: [],
                          tools: [],
                          pending: false,
                          steers: false,
                          owned: false,
                          scheduled: false,
                          edited: false,
                      },
                  ]
                : visible,
        [visible, liveId, liveText],
    )
    const incomplete = earlier
    const searchedRef = useRef(searched)
    const incompleteRef = useRef(incomplete)
    searchedRef.current = searched
    incompleteRef.current = incomplete

    // Skip rebuilding Find's maps on every streaming token while the Find bar is closed.
    useEffect(() => {
        if (finding.open) find.update(searched, incomplete)
    }, [find, finding.open, searched, incomplete])

    function bring(row: string, measure: LandingHost['measure'], landed: () => void) {
        const at = visible.findIndex((m) => m.id === row)
        const index =
            history && at >= 0
                ? history.positions.filter((position) => position <= at).length - 1
                : at
        landing.current?.()
        scroll.setReading()
        scroll.beginLanding()
        let tries = 0
        landing.current = land({
            frame: (fn) => {
                requestAnimationFrame(fn)
            },
            measure,
            approach: () => {
                if (index < 0) list.current?.scrollToEnd({ animated: false })
                else
                    list.current?.scrollToIndex({
                        index,
                        viewPosition: 0.5,
                        viewOffset: -aim(tries++) * scroll.listHeight,
                        animated: false,
                    })
                return scroll.bodyHeight
            },
            scroll: (y) => {
                scroll.setOffset(y)
                list.current?.scrollToOffset({ offset: y, animated: false })
            },
            interrupted: () => scroll.userActive,
            landed: (y) => {
                scroll.endLanding()
                scroll.suppressAutoLoad(250)
                if (y !== undefined) scroll.setOffset(y)
                const fits = scroll.bodyHeight <= scroll.listHeight
                scroll.setAnchor(fits ? undefined : anchorAt(positions.current, scroll.offset))
                scroll.setFollowing(fits && !older)
                setAway(!fits)
                landed()
            },
        })
        return history?.rows[index]?.id
    }

    const known = () => ({
        offset: scroll.offset,
        view: scroll.listHeight,
        body: scroll.bodyHeight,
    })
    const scroller = () => list.current?.getNativeScrollRef() as Parameters<typeof measureMatch>[0]

    const locatePrependAnchor = useCallback(
        (anchor: PrependAnchor) => {
            if (anchor.tries >= 6) return
            const index = rowsRef.current.findIndex((row) => row.id === anchor.row)
            if (index < 0) return
            anchor.tries++
            list.current?.scrollToIndex({
                index,
                viewPosition: 0,
                viewOffset: anchor.viewportOffset,
                animated: false,
            })
            requestAnimationFrame(() => {
                const pendingPrepend = prependRef.current
                if (!pendingPrepend || pendingPrepend.located || !scroll.prependActive) return
                const applied = applyPrependAnchor(scroller(), pendingPrepend)
                if (!applied) return
                prependRef.current = applied.next
                if (applied.located) {
                    scroll.settlePrepend(applied.offset, applied.shifted)
                }
            })
        },
        [scroll],
    )

    useEffect(() => {
        if (ready) disableScrollAnchoring(scroller())
    }, [ready, id])

    // Synchronously compensate DOM scrollTop before paint when earlier messages prepend on web.
    React.useLayoutEffect(() => {
        const pendingPrepend = prependRef.current
        if (!pendingPrepend) return
        const applied = applyPrependAnchor(scroller(), pendingPrepend)
        if (!applied) return
        prependRef.current = applied.next
        if (applied.located) {
            scroll.settlePrepend(applied.offset, applied.shifted)
        } else {
            locatePrependAnchor(applied.next)
        }
    }, [prependSeq, scroll, locatePrependAnchor])

    const showMatch = React.useEffectEvent(() => {
        if (!found) return
        const row = bring(
            found.message,
            (done) => measureMatch(scroller(), matchPlace.current, known(), done),
            () => {
                if (!match) keepPlace()
            },
        )
        if (row && history?.groups.has(row)) expandTools(row)
    })
    useEffect(() => {
        if (finding.landing) showMatch()
    }, [finding.landing])

    function keepPlace(near = false) {
        const firstId = messagesRef.current[0]?.id
        if (firstId)
            remember(
                places,
                id,
                near
                    ? undefined
                    : {
                          first: firstId,
                          width,
                          anchor: scroll.anchor,
                          offset: scroll.offset,
                          cursors: [undefined],
                      },
            )
    }
    prependSettledRef.current = () => {
        if (!match && !scroll.following) keepPlace(false)
    }

    const findButton = useRef<React.ComponentRef<typeof View>>(null)
    const giveBack = useRef<() => boolean>(() => true)
    const [asked, ask] = useState({ taken: true })
    function openFind(backFocus = holdFocus()) {
        if (!find.view.open) giveBack.current = backFocus
        find.update(searchedRef.current, incompleteRef.current)
        find.show()
        ask({ taken: false })
    }
    function closeFind() {
        find.close()
        dismissKeyboard()
        if (!giveBack.current()) composerRef.current?.focus()
    }
    const [chosen, setChosen] = useState<string>()
    const choosing = useRef(false)
    function chooseMatch() {
        if (!found || !visible.some((m) => m.id === found.message)) return closeFind()
        choosing.current = true
        setChosen(found.message)
        find.close()
        dismissKeyboard()
    }
    const searchEarlier = () => loadEarlier()
    const openWanted = React.useEffectEvent(async (findReq: FindRequest) => {
        took()
        if (!messages.some((m) => m.id === findReq.message))
            await load('quote', { target: findReq.message })
        if (live.current) {
            find.update(searchedRef.current, incompleteRef.current)
            find.show(findReq)
        }
    })
    useEffect(() => {
        if (wanted && ready) void openWanted(wanted)
    }, [wanted, ready])

    const findReady = React.useEffectEvent(() => ready && !preview && !expandedCall)
    const findHere = React.useEffectEvent(() => openFind())
    useEffect(
        () =>
            shortcuts.conversation({
                ready: () => findReady(),
                open: () => find.view.open,
                find: () => findHere(),
                next: find.next,
                previous: find.previous,
            }),
        [shortcuts, find],
    )
    const inFind = useRef(false)
    const escapeFind = React.useEffectEvent(() => (inFind.current ? closeFind() : find.close()))
    const findShown = finding.open && !expandedCall
    useEffect(() => (findShown ? watchEscape(() => escapeFind()) : undefined), [findShown])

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
    const shownModel = id ? model : newChat ? firstModel?.name ?? newChat.name : ''
    const showModel = prefs.statusBar && !!shownModel && !short && !speech.dictating && !run
    const meter = useContextMeter(request, thread.id, !!id && prefs.contextRing, !!run)
    const selected = messages.find((v) => v.id === actionId)
    useBackAction(!!preview, () => setPreview(undefined))

    // Stable ref-backed action callbacks so React.memo(ChatMessageItem) keeps hits across renders.
    const latestActions = useRef<MessageItemActions>({
        openQuote: () => {},
        openFile: () => {},
        quoteMessage: () => {},
        toggleReadAloud: () => {},
        openMessageActions: () => {},
        openBot: () => {},
        openSkill: () => {},
        openPage: () => {},
        openMessage: () => {},
        openWork: () => {},
        chooseCard: () => {},
        answerCard: () => {},
        toggleTools: () => {},
        openFixMessage: () => {},
        openDreamMessage: () => {},
    })
    latestActions.current = {
        openQuote: (target, reply) => {
            dismissKeyboard()
            void load('quote', { target, reply })
        },
        openFile: (file) => {
            dismissKeyboard()
            setPreview(file)
        },
        quoteMessage: (quote) => {
            composerRef.current?.setQuote(quote)
        },
        toggleReadAloud: (m, readingAloud) => {
            dismissKeyboard()
            if (readingAloud) controls?.stop()
            else if (voices) controls?.play(request, { messageId: m.id }, voices.limits)
        },
        openMessageActions: (messageId) => {
            dismissKeyboard()
            setActionId(messageId)
        },
        openBot,
        openSkill: (skillId) => {
            dismissKeyboard()
            openSkill(skillId)
        },
        openPage: (place) => {
            dismissKeyboard()
            openPage(place)
        },
        openKeptPage: (id) => {
            dismissKeyboard()
            openKeptPage?.(id)
        },
        openMessage: (place) => {
            dismissKeyboard()
            openMessage(place)
        },
        openWork: (selection) => {
            dismissKeyboard()
            openWork(selection)
        },
        chooseCard: (m, intent) => void chooseCard(m, intent),
        answerCard: (m, card, answer) => void answerCard(m, card, answer),
        toggleTools: (itemId) => {
            dismissKeyboard()
            scroll.suppressAutoLoad(300)
            if (scroll.following && !scroll.userActive) {
                scroll.setOffset(Math.max(0, scroll.bodyHeight - scroll.listHeight))
            }
            resizingTools.current = true
            expandTools((current) => (current === itemId ? undefined : itemId))
        },
        openFixMessage: (target) => {
            dismissKeyboard()
            void load('quote', { target })
        },
        openDreamMessage: ({ threadId, messageId }) => {
            dismissKeyboard()
            if (threadId === id) void load('quote', { target: messageId })
            else openMessage({ thread: threadId, id: messageId })
        },
    }

    const stableActions = useMemo<MessageItemActions>(
        () => ({
            openQuote: (target, reply) => latestActions.current.openQuote(target, reply),
            openFile: (file) => latestActions.current.openFile(file),
            quoteMessage: (quote) => latestActions.current.quoteMessage(quote),
            toggleReadAloud: (m, readingAloud) =>
                latestActions.current.toggleReadAloud(m, readingAloud),
            openMessageActions: (messageId) => latestActions.current.openMessageActions(messageId),
            openBot: (bot) => latestActions.current.openBot(bot),
            openSkill: (skillId) => latestActions.current.openSkill(skillId),
            openPage: (place) => latestActions.current.openPage(place),
            openKeptPage: (id) => latestActions.current.openKeptPage?.(id),
            openMessage: (place) => latestActions.current.openMessage(place),
            openWork: (selection) => latestActions.current.openWork(selection),
            chooseCard: (m, intent) => latestActions.current.chooseCard(m, intent),
            answerCard: (m, card, answer) => latestActions.current.answerCard(m, card, answer),
            toggleTools: (itemId) => latestActions.current.toggleTools(itemId),
            openFixMessage: (target) => latestActions.current.openFixMessage(target),
            openDreamMessage: (place) => latestActions.current.openDreamMessage(place),
        }),
        [],
    )

    const onFooterHeight = useCallback((height: number) => {
        footerHeight.current = height
    }, [])

    const onLiveReplyLayout = useCallback(
        (y: number, height: number) => {
            if (!run) return
            stream.current = { id: run, y, height }
            settleStream()
        },
        [run, settleStream],
    )

    const onDraftReady = useCallback(() => {
        draftReadyRef.current = true
        setDraftReady(true)
    }, [])

    const onDeliverResetOverlays = useCallback(() => {
        setPreview(undefined)
        setOptions(false)
        setActionId(undefined)
        expandCall(false)
    }, [])

    const onOpenOptions = useCallback(() => {
        dismissKeyboard()
        setOptions(true)
    }, [dismissKeyboard])

    const onStopRun = useCallback(() => void control('stop'), [control])

    const onDismissUnconfirmed = useCallback((clearDraft: boolean) => {
        setUnconfirmed(undefined)
        if (!clearDraft) return
    }, [])

    const onCheckUnconfirmed = useCallback(() => jump(), [jump])

    const onAnswerApproval = useCallback(
        (call: string, approve: boolean, for15Minutes?: boolean, always?: boolean) =>
            void control('answer', call, approve, for15Minutes, always),
        [control],
    )

    const cardDisabled = loading || sending || answering.current !== undefined
    const canSpeak = !!voices?.speak.selected
    const speechBlocked = speech.dictating || audio.phase === 'call'
    const playingMessageId = audio.phase === 'playing' ? audio.id : undefined

    const runningHandoffTools = useMemo(
        () => (activity?.tools.some((tool) => !!tool.handoff) ? activity.tools : undefined),
        [activity?.tools],
    )

    const renderItem = useCallback(
        ({ item, index }: { item: Message; index: number }) => {
            const group = history?.groups.get(item.id)
            const position = history?.positions[index] ?? index
            const previousCreatedAt = visible[position - 1]?.createdAt
            const rowSuggestions = placedRules.after.get(item.id)
            const hasRunningHandoff = item.handoffs?.some(
                (h) => h.source?.run === run && h.outcome === 'running',
            )
            const rowCardAction = cardAction?.id === item.id ? cardAction : undefined
            const rowSuggestionAction = rowSuggestions?.some((s) => s.source.id === cardAction?.id)
                ? cardAction
                : undefined
            const rowCardResponse =
                response && item.cards?.some((card) => card.toolCallId === response.call)
                    ? response
                    : undefined
            const groupMarks =
                group && expandedTools === item.id
                    ? group.map((m) => find.marksFor(m.id))
                    : undefined

            return (
                <ChatMessageItem
                    item={item}
                    position={position}
                    previousCreatedAt={previousCreatedAt}
                    group={group}
                    expanded={expandedTools === item.id}
                    thread={thread}
                    bot={bot}
                    bots={bots}
                    name={name}
                    request={request}
                    manage={manage}
                    width={width}
                    document={document}
                    quiet={quiet}
                    measure={measure}
                    timeFormat={prefs.time}
                    toolCalls={prefs.toolCalls}
                    busy={sending || fileBusy}
                    loading={loading}
                    sending={sending}
                    fileBusy={fileBusy}
                    draftReady={draftReady}
                    blocked={blocked}
                    cardDisabled={cardDisabled}
                    canSpeak={canSpeak}
                    speechBlocked={speechBlocked}
                    playingMessageId={playingMessageId === item.id ? playingMessageId : undefined}
                    matchHere={match === item.id}
                    replyId={match === item.id ? replyId : undefined}
                    chosenHere={chosen === item.id}
                    choosingRef={choosing}
                    returnActionRef={returnAction}
                    matchPlace={matchPlace}
                    marks={find.marksFor(item.id)}
                    groupMarks={groupMarks}
                    cardAction={rowCardAction}
                    suggestionAction={rowSuggestionAction}
                    cardResponse={rowCardResponse}
                    cardLocks={cardLocksByMessage.get(item.id)}
                    deferCards={deferredRunCardIds.has(item.id)}
                    liveHandoffTools={hasRunningHandoff ? runningHandoffTools : undefined}
                    run={hasRunningHandoff ? run : undefined}
                    suggestions={rowSuggestions}
                    fixRows={placed.after.get(item.id)}
                    dreamRows={dreamt.after.get(item.id)}
                    fixes={fixes}
                    dreams={dreams}
                    messages={messages}
                    actions={stableActions}
                />
            )
        },
        [
            history,
            visible,
            placedRules,
            run,
            cardAction,
            response,
            expandedTools,
            find,
            finding.matches,
            finding.index,
            finding.landing,
            thread,
            bot,
            bots,
            name,
            request,
            manage,
            width,
            document,
            quiet,
            measure,
            prefs.time,
            prefs.toolCalls,
            loading,
            sending,
            fileBusy,
            draftReady,
            blocked,
            cardDisabled,
            canSpeak,
            speechBlocked,
            playingMessageId,
            match,
            replyId,
            chosen,
            cardLocksByMessage,
            deferredRunCardIds,
            runningHandoffTools,
            placed,
            dreamt,
            fixes,
            dreams,
            messages,
            stableActions,
        ],
    )

    if (preview)
        return (
            <FilePreview
                file={preview}
                request={request}
                close={() => setPreview(undefined)}
                actions={<ShareFile key={preview.id} file={preview} />}
            />
        )

    const header = (dial?: React.ReactNode) => (
        <View
            style={[
                s.bar,
                { borderColor: c.line },
                narrow && {
                    gap: layout.tiny,
                    paddingHorizontal: layout.small,
                    minHeight: layout.phoneHeader,
                },
                short && { minHeight: 48, paddingVertical: 0 },
            ]}
        >
            {width < layout.phone && (
                <Button
                    title="Back to chats"
                    icon="‹"
                    press={() => {
                        dismissKeyboard()
                        back()
                    }}
                />
            )}
            {thread.isYours ? null : width < layout.phone ? (
                <Button
                    title="Jump"
                    press={() => {
                        dismissKeyboard()
                        shortcuts.run('jump')
                    }}
                    style={{ paddingHorizontal: 0 }}
                >
                    <Face bot={bot} pose={run ? 'Rest' : pose} size={layout.identity} />
                </Button>
            ) : (
                <Face bot={bot} pose={run ? 'Rest' : pose} size={desktop?.header ?? layout.identity} />
            )}
            <View style={s.fill}>
                <T kind={narrow ? 'name' : 'chatName'} lines={narrow ? 2 : 1}>
                    {name}
                </T>
                {!thread.isYours && (!quiet || !thread.isMain || thread.isShared || thread.contextFromPosition != null) && (
                    <T kind="sub" one>
                        {thread.contextFromPosition != null
                            ? 'Earlier context off'
                            : thread.isShared
                              ? 'Shared chat'
                              : label(thread)}
                    </T>
                )}
            </View>
            {metrics.canWiden && widthMenu}
            {dial}
            {!!id && <Button
                ref={findButton}
                title="Find in conversation"
                disabled={!ready}
                press={() =>
                    openFind(() => {
                        focusControl(findButton.current)
                        return true
                    })
                }
            >
                <Icon name="Search" color={c.sub} />
            </Button>}
            {id && thread.isYours ? (
                <Menu title="Chat actions" items={[
                    ...(boards ? [
                        { title: 'Add to project', mark: 'Plus' as const, press: () => setFiling('project') },
                        { title: 'Capture', mark: 'Plus' as const, press: () => setFiling('capture') },
                    ] : []),
                    {
                        title: 'Delete chat', mark: 'Trash' as const, danger: true, disabled: !!run || sending || fileBusy,
                        press: () => { setDeleteError(''); setDeleting(true) },
                    },
                ]} />
            ) : typeof botMenu === 'function'
                ? botMenu(id && boards ? [
                    { title: 'Add to project', mark: 'Plus' as const, press: () => setFiling('project') },
                    { title: 'Capture', mark: 'Plus' as const, press: () => setFiling('capture') },
                ] : undefined)
                : botMenu}
            {filing && id && <ChatWork request={request} thread={id}
                projectId={thread.projectId} mode={filing} close={() => setFiling(undefined)} />}
            {!!id && !uncertainDecision && (
                <Button
                    ref={(node) => {
                        if (node && returnToReload.current) {
                            returnToReload.current = false
                            focusControl(node)
                        }
                    }}
                    title="Reload conversation"
                    icon="↻"
                    press={() => {
                        dismissKeyboard()
                        reloadBots()
                        retryConversation()
                    }}
                />
            )}
        </View>
    )

    const showFloatingAction = !!replyId || ((away || older) && !unconfirmed)

    return (
        <View
            style={s.fill}
            onLayout={(event) => {
                const { width: w, height: h } = event.nativeEvent.layout
                viewportSize.current = { width: w, height: h }
                const next = measureViewport(w, h, runningOrVoice, fontScale, width, desktop?.column)
                setMetrics((previous) => (sameViewportMetrics(previous, next) ? previous : next))
            }}
        >
            {selected && (
                <MessagePanel
                    message={selected}
                    {...{ removed, forked, messages, run, request }}
                    thread={id}
                    close={closeActions}
                    replace={(item) => {
                        setMessages((listRows) =>
                            listRows.map((v) => (v.id === item.id ? item : v)),
                        )
                        closeActions()
                    }}
                    changed={(next) => {
                        setActionId(undefined)
                        setUndo(undefined)
                        setNotice('')
                        setActivity(undefined)
                        setRun(next)
                        resetEarlierLoad()
                        scroll.setFollowing(true)
                        void load('latest')
                    }}
                />
            )}
            {work && (
                <DelegatedWork
                    key={work.target.thread}
                    target={work.target}
                    request={request}
                    bot={bots.find((item) => item.id === work.target.bot)}
                    close={closeWork}
                    outcome={outcome ?? work.outcome}
                    reconnecting={reconnecting}
                />
            )}
            {options && !id && newChat && (
                <NewChatModel {...{ request }} current={newChat} chosen={firstModel} choose={setFirstModel}
                    close={() => setOptions(false)} />
            )}
            {options && !!id && (
                <Options
                    locked={!!run || messages.some((m) => m.pending) || !ready}
                    {...{ thread, request, updated, inboxVersion }}
                    bot={name}
                    close={() => setOptions(false)}
                    changed={setModel}
                />
            )}
            {thread.isYours ? header() : (
                <ConversationCall key={key} thread={id} {...{ request, bot, header }} expand={expandCall} />
            )}
            {deleting && <Confirmation title="Delete chat?" summary={name} action="Delete chat" danger
                busy={removing} error={deleteError} cancel={() => setDeleting(false)} confirm={deleteChat} />}
            {findShown && (
                <>
                    <FindBar
                        {...{ store, asked }}
                        loading={loading || loadingEarlier}
                        within={inFind}
                        bot={name}
                        close={closeFind}
                        choose={chooseMatch}
                        earlier={earlier ? searchEarlier : undefined}
                    />
                    {!!earlierError && (
                        <View style={{ width: '100%', maxWidth, alignSelf: 'center', paddingHorizontal: layout.inset }}>
                            <Problem text={earlierError} retry={() => void loadEarlier()} />
                        </View>
                    )}
                </>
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
                    <View style={[s.fill, { position: 'relative' }]}>
                        <FlatList
                            {...scrolling}
                            testID="chat-history"
                            CellRendererComponent={Cell}
                            initialNumToRender={pageSize}
                            maxToRenderPerBatch={pageSize}
                            accessibilityLabel="Conversation history"
                            ref={list}
                            data={rows}
                            renderItem={renderItem}
                            keyExtractor={(item) => item.id}
                            // The row is below everything drawn so far. A place guessed from the average
                            // height can fall short, and the list would then draw nothing new.
                            onScrollToIndexFailed={(info) => {
                                const pendingPrepend = prependRef.current
                                if (pendingPrepend && !pendingPrepend.located && scroll.prependActive) {
                                    const estimated = Math.max(
                                        0,
                                        info.averageItemLength * info.index - pendingPrepend.viewportOffset,
                                    )
                                    list.current?.scrollToOffset({
                                        offset: estimated,
                                        animated: false,
                                    })
                                    return
                                }
                                list.current?.scrollToOffset({
                                    offset: Math.max(0, scroll.bodyHeight - scroll.listHeight),
                                    animated: false,
                                })
                            }}
                            keyboardShouldPersistTaps="handled"
                            keyboardDismissMode={touchMobile ? 'on-drag' : 'interactive'}
                            style={s.fill}
                            contentContainerStyle={{
                                paddingHorizontal: desktop?.inset ?? (width > 620 ? 26 : 16),
                                paddingVertical: short ? 5 : 15,
                                gap: 5,
                            }}
                            removeClippedSubviews={false}
                            maintainVisibleContentPosition={
                                Platform.OS === 'ios' || Platform.OS === 'android'
                                    ? { minIndexForVisible: 0 }
                                    : undefined
                            }
                            onTouchStart={() => scroll.touchStart()}
                            onTouchEnd={() => scroll.touchEnd()}
                            onTouchCancel={() => scroll.touchEnd()}
                            onScrollBeginDrag={() => scroll.beginDrag()}
                            onMomentumScrollBegin={() => scroll.momentumBegin()}
                            onMomentumScrollEnd={() => scroll.momentumEnd()}
                            onScroll={(e) => {
                                const { contentSize, layoutMeasurement, contentOffset } = e.nativeEvent
                                if (!ready) return
                                const result = scroll.onScroll({
                                    contentHeight: contentSize.height,
                                    viewHeight: layoutMeasurement.height,
                                    viewWidth: layoutMeasurement.width,
                                    contentOffsetY: contentOffset.y,
                                    older,
                                    hasEarlier:
                                        earlier && !loading && !loadingEarlier && !earlierError && !error,
                                    positions: positions.current,
                                })
                                if (result.ignored) return
                                if (result.userScrolled) {
                                    if (Platform.OS === 'web' || Platform.OS === 'windows')
                                        scroll.webGesture()
                                    if (run) pastStart.current = run
                                    setAway(result.away)
                                    if (result.near && thread.attention?.hasNew && !seen.current) {
                                        seen.current = true
                                        request('seen', { thread: id }).catch(() => {
                                            seen.current = false
                                        })
                                    }
                                    if (!match) keepPlace(result.near)
                                }
                                if (result.loadEarlier) void loadEarlier()
                            }}
                            scrollEventThrottle={32}
                            onScrollEndDrag={(e) => scroll.endDrag(e.nativeEvent.velocity?.y)}
                            onContentSizeChange={(_, height) => {
                                scroll.setBodyHeight(height)
                                const pendingPrepend = prependRef.current
                                if (pendingPrepend && scroll.prependActive) {
                                    const wasLocated = pendingPrepend.located
                                    const applied = applyPrependAnchor(scroller(), pendingPrepend)
                                    if (applied) {
                                        prependRef.current = applied.next
                                        if (applied.located) {
                                            if (applied.shifted || !wasLocated) {
                                                scroll.settlePrepend(applied.offset, applied.shifted)
                                            }
                                        } else {
                                            locatePrependAnchor(applied.next)
                                        }
                                    }
                                }
                                if (resizingTools.current) {
                                    resizingTools.current = false
                                    const near =
                                        !older &&
                                        isNearEnd(height, scroll.listHeight, scroll.offset)
                                    scroll.setFollowing(near)
                                    setAway(!near)
                                } else if (!older) settleStream()
                            }}
                            onLayout={(event) => {
                                const { width: lw, height: lh } = event.nativeEvent.layout
                                scroll.onViewportLayout(lw, lh, {
                                    ready,
                                    older,
                                    match,
                                    positions: positions.current,
                                })
                            }}
                            ListHeaderComponent={(() => {
                                const showHeader =
                                    earlier || loadingEarlier || (!!earlierError && !findShown)
                                const keepMounted =
                                    Platform.OS === 'ios' || Platform.OS === 'android'
                                if (!showHeader && !keepMounted) return undefined
                                return (
                                    <View
                                        style={
                                            showHeader
                                                ? {
                                                      minHeight: c.desktop?.target ?? layout.target,
                                                      justifyContent: 'center',
                                                      alignItems: 'center',
                                                  }
                                                : { marginBottom: -5 }
                                        }
                                    >
                                        {!showHeader ? null : loadingEarlier ? (
                                            <Pending>Loading earlier messages…</Pending>
                                        ) : earlierError ? (
                                            <Problem
                                                text={earlierError}
                                                retry={() => {
                                                    earlierButtonActivated.current = true
                                                    void loadEarlier()
                                                }}
                                            />
                                        ) : (
                                            <Button
                                                ref={earlierButtonRef}
                                                title="Earlier messages"
                                                disabled={loading}
                                                press={() => {
                                                    dismissKeyboard()
                                                    earlierButtonActivated.current = true
                                                    void loadEarlier()
                                                }}
                                            />
                                        )}
                                    </View>
                                )
                            })()}
                            ListEmptyComponent={
                                !thread.isYours && ready && !run && !error ? (
                                    <View style={[s.center, s.inset]}>
                                        <Face bot={bot} full size={106} />
                                        <T kind="name">
                                            {botPaused ? name : 'Start a chat with ' + name}
                                        </T>
                                        {starter && !blocked && !hasDraft && !unconfirmed && (
                                            <Button
                                                primary
                                                title={
                                                    starter.computer
                                                        ? 'Check installed tools'
                                                        : 'Plan my day'
                                                }
                                                press={tryJob}
                                            />
                                        )}
                                    </View>
                                ) : undefined
                            }
                            ListFooterComponent={
                                <ChatLiveFooter
                                    older={older}
                                    canLoadNewer={!!nextPage}
                                    loading={loading}
                                    onLoadNewer={() => {
                                        dismissKeyboard()
                                        void load('next')
                                    }}
                                    run={run}
                                    activity={activity}
                                    reconnecting={reconnecting}
                                    approval={approval}
                                    openWaiting={openWaiting}
                                    working={working}
                                    paused={paused}
                                    pose={pose}
                                    bot={bot}
                                    bots={bots}
                                    name={name}
                                    thread={thread}
                                    change={change}
                                    obscured={options || !!preview || !!actionId || findShown}
                                    request={request}
                                    manage={manage}
                                    workOpen={!!work}
                                    expandedCall={expandedCall}
                                    sending={sending}
                                    liveText={liveText}
                                    liveMarks={liveMarks}
                                    matchPlace={matchPlace}
                                    messages={messages}
                                    deferredCards={deferredCards}
                                    suggestions={placedRules.end}
                                    cardAction={cardAction}
                                    cardDisabled={cardDisabled}
                                    chooseCard={stableActions.chooseCard}
                                    endFixes={placed.end}
                                    fixes={fixes}
                                    endDreams={dreamt.end}
                                    dreams={dreams}
                                    notice={notice}
                                    openSkill={stableActions.openSkill}
                                    openPage={stableActions.openPage}
                                    openMessage={stableActions.openMessage}
                                    openWork={stableActions.openWork}
                                    openFixMessage={stableActions.openFixMessage}
                                    openDreamMessage={stableActions.openDreamMessage}
                                    answerApproval={onAnswerApproval}
                                    onFooterHeight={onFooterHeight}
                                    onLiveReplyLayout={onLiveReplyLayout}
                                />
                            }
                        />
                        {/* Floating transcript overlays: never resize FlatList when toggling. */}
                        {loading && (
                            <View
                                pointerEvents="none"
                                style={{
                                    position: 'absolute',
                                    top: layout.gap,
                                    left: 0,
                                    right: 0,
                                    alignItems: 'center',
                                }}
                            >
                                <View
                                    style={{
                                        backgroundColor: c.panel,
                                        borderWidth: layout.line,
                                        borderColor: c.line,
                                        borderRadius: layout.card,
                                        paddingHorizontal: layout.inset,
                                        paddingVertical: layout.small,
                                    }}
                                >
                                    <Pending>Updating conversation…</Pending>
                                </View>
                            </View>
                        )}
                        {(showFloatingAction || (reconnecting && (away || older))) && (
                            <View
                                pointerEvents="box-none"
                                style={{
                                    position: 'absolute',
                                    bottom: layout.gap,
                                    left: layout.inset,
                                    right: layout.inset,
                                    alignItems: 'center',
                                    gap: layout.small,
                                }}
                            >
                                {reconnecting && (away || older) && (
                                    <View
                                        pointerEvents="none"
                                        accessibilityLiveRegion="polite"
                                        style={{
                                            backgroundColor: c.panel,
                                            borderWidth: layout.line,
                                            borderColor: c.line,
                                            borderRadius: layout.card,
                                            paddingHorizontal: layout.inset,
                                            paddingVertical: layout.small,
                                        }}
                                    >
                                        <T kind="sub" center>
                                            Reconnecting… You can keep drafting.
                                        </T>
                                    </View>
                                )}
                                {replyId ? (
                                    <Button
                                        title="Back to reply"
                                        disabled={loading}
                                        press={() => {
                                            dismissKeyboard()
                                            void load('quote', { target: replyId })
                                        }}
                                        style={{
                                            backgroundColor: c.panel,
                                            borderWidth: layout.line,
                                            borderColor: c.edge,
                                        }}
                                    />
                                ) : (away || older) && !unconfirmed ? (
                                    <Button
                                        title="Jump to latest"
                                        disabled={loading}
                                        press={jump}
                                        style={{
                                            backgroundColor: c.panel,
                                            borderWidth: layout.line,
                                            borderColor: c.edge,
                                        }}
                                    >
                                        <View style={s.row}>
                                            <View style={{ transform: [{ rotate: '90deg' }] }}>
                                                <Icon name="Next" color={c.intent} />
                                            </View>
                                            <T kind="name" color={c.intent}>
                                                Jump to latest
                                            </T>
                                        </View>
                                    </Button>
                                ) : null}
                            </View>
                        )}
                    </View>
                )}
                {uncertainDecision ? (
                    <Recovery
                        text={error}
                        action={{ title: 'Reload conversation', press: retryConversation }}
                    />
                ) : (
                    !!error && !unconfirmed && <Problem text={error} retry={id ? retryConversation : undefined} />
                )}
                {!id && error === 'Connect a model first.' && connect && <Button title="Connect a model" press={connect} />}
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
                            press={() => void restore()}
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
                            <T kind="sub" color={c.error}>
                                {audio.error}
                            </T>
                        </View>
                        <SpeechButton
                            title="Dismiss audio error"
                            icon="×"
                            press={() => controls?.stop()}
                        />
                    </View>
                )}
                <ChatComposer
                    bots={mentionable(bots, thread.botId, spaceId)}
                    setBots={setBots}
                    startChat={startChat}
                    discardEmpty={discardEmpty}
                    started={started}
                    attachment={initialSend && 'draft' in initialSend ? initialSend : undefined}
                    ref={composerRef}
                    thread={thread}
                    storageKey={key}
                    name={name}
                    width={width}
                    short={short}
                    inline={inline}
                    maxHeight={maxHeight}
                    prefs={prefs}
                    request={request}
                    ready={ready}
                    run={run}
                    hasActivity={!!activity}
                    reconnecting={reconnecting}
                    loading={loading}
                    sending={sending}
                    paused={paused}
                    botPaused={botPaused}
                    workOpen={!!work}
                    modalOpen={!!(work || preview || actionId || options || expandedCall)}
                    error={error}
                    unconfirmed={unconfirmed}
                    model={shownModel}
                    showModel={showModel}
                    meter={meter}
                    memory={memory}
                    chooseImageReader={chooseImageReader}
                    speech={speech}
                    delivery={delivery}
                    findingOpen={finding.open}
                    closeFind={find.close}
                    onDraftReady={onDraftReady}
                    onDraftPresence={setHasDraft}
                    onFileBusyChange={setFileBusy}
                    onDeliverResetOverlays={onDeliverResetOverlays}
                    onPreviewFile={stableActions.openFile}
                    onOpenOptions={onOpenOptions}
                    onOpenSkill={stableActions.openSkill}
                    onStopRun={onStopRun}
                    onNotice={setNotice}
                    onDismissUnconfirmed={onDismissUnconfirmed}
                    onCheckUnconfirmed={onCheckUnconfirmed}
                    onSend={handleSend}
                />
            </View>
        </View>
    )
}
