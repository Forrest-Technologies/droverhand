import React from 'react'
import { Platform, View } from 'react-native'
import AgentCardView from './AgentCard'
import type { AgentCard, CardAnswer } from './agentCards'
import type { Activity, Bot, Message, Request, StoredFile, Thread } from './client'
import { WhyThis, SteeringCard } from './LeadActivityPanel'
import { ChatNoteLine } from './ChatNoteLine'
import ConnectCard from './ConnectCard'
import { Outreach, SuggestedRule } from './ConversationCard'
import ProposeCard from './ProposeCard'
import { outreachFor, type Decision, type PlacedSuggestion } from './conversationDecisions'
import type { Marks } from './conversationFind'
import Copy from './Copy'
import { Delegation, ExchangeLine, type WorkSelection } from './Delegation'
import DreamLine from './DreamLine'
import type { Dream } from './dreams'
import { focusControl } from './Feedback'
import { FoundIn, FoundWords } from './findMarks'
import type { MatchPlace } from './findPlatform'
import { filePart, toolPart } from './findText'
import Initiative from './Initiative'
import LookupCard, { type LookupLinks } from './LookupCard'
import { canCopy, quoteDraft, reactions } from './messageActions'
import { MessageActions, MessageRow } from './MessageRow'
import Reply from './Reply'
import ReplyLinks from './ReplyLinks'
import SkillFixLine from './SkillFixLine'
import { AnsweredSkill } from './SkillProposal'
import type { SkillFix } from './skillProposals'
import { SpeechButton } from './SpeechBar'
import { cardLayout, layout, useTheme } from './theme'
import { dayHeading } from './timestamp'
import { TimestampLabel } from './TimestampLabel'
import { ToolCallLine } from './ToolCallLine'
import { shownCalls } from './toolCalls'
import type { ChatPreferences } from './typing'
import { Button, Face, Icon, s, T } from './ui'
import type { Dreams } from './useDreams'
import type { SkillFixes } from './useSkillFixes'

type MessageContextEvent = {
    target?: {
        closest(query: string): unknown
        ownerDocument?: { getSelection?(): unknown }
    }
    preventDefault(): void
}

export type CardActionState = {
    id: string
    busy?: string
    error?: string
    status?: string
}

export type CardResponseState = {
    call: string
    busy?: boolean
    error?: string
    locked?: string
}

export type MessageItemActions = {
    openQuote: (target: string, reply?: string) => void
    openFile: (file: StoredFile) => void
    quoteMessage: (quote: NonNullable<ReturnType<typeof quoteDraft>>) => void
    toggleReadAloud: (message: Message, readingAloud: boolean) => void
    openMessageActions: (id: string) => void
    openBot: (bot: Bot) => void
    openSkill: (id?: string) => void
    openPage: LookupLinks['openPage']
    openKeptPage?: (id: string) => void
    openMessage: LookupLinks['openMessage']
    openWork: (work: WorkSelection) => void
    chooseCard: (message: Message, intent: Decision) => void
    answerCard: (message: Message, card: AgentCard, answer: CardAnswer) => void
    toggleTools: (id: string) => void
    openFixMessage: (target: string) => void
    openDreamMessage: (place: { threadId: string; messageId: string }) => void
}

// Marks the message that holds the current match, as a place and not as a state.
export function FindRing() {
    const c = useTheme()
    return (
        <View
            pointerEvents="none"
            testID="find-ring"
            style={{
                position: 'absolute',
                top: -layout.small,
                right: -layout.gap,
                bottom: -layout.small,
                left: -layout.gap,
                borderWidth: cardLayout.focus,
                borderColor: c.sub,
                borderRadius: layout.card,
            }}
        />
    )
}

export type ChatMessageItemProps = {
    item: Message
    position: number
    previousCreatedAt?: string
    group?: Message[]
    expanded: boolean
    thread: Thread
    bot?: Bot
    bots: Bot[]
    name: string
    request: Request
    manage: boolean
    width: number
    document: boolean
    quiet: boolean
    measure?: number
    timeFormat: ChatPreferences['time']
    toolCalls: ChatPreferences['toolCalls']
    busy: boolean
    loading: boolean
    sending: boolean
    fileBusy: boolean
    draftReady: boolean
    blocked: boolean
    cardDisabled: boolean
    canSpeak: boolean
    speechBlocked: boolean
    playingMessageId?: string
    matchHere: boolean
    replyId?: string
    chosenHere: boolean
    choosingRef: React.RefObject<boolean>
    returnActionRef: React.RefObject<string | undefined>
    matchPlace: React.RefObject<MatchPlace | undefined>
    marks?: Marks
    groupMarks?: (Marks | undefined)[]
    cardAction?: CardActionState
    suggestionAction?: CardActionState
    cardResponse?: CardResponseState
    cardLocks?: (string | undefined)[]
    deferCards?: boolean
    liveHandoffTools?: Activity['tools']
    run?: string
    suggestions?: PlacedSuggestion[]
    fixRows?: SkillFix[]
    dreamRows?: Dream[]
    fixes: SkillFixes
    dreams: Dreams
    messages: Message[]
    actions: MessageItemActions
}

export default React.memo(function ChatMessageItem(props: ChatMessageItemProps) {
    const c = useTheme()
    const {
        item,
        position,
        previousCreatedAt,
        group,
        expanded,
        fixRows,
        dreamRows,
        suggestions,
        fixes,
        dreams,
        messages,
        name,
        actions,
    } = props

    const day = dayHeading(item.createdAt, previousCreatedAt)
    const divider = day ? (
        <View style={{ paddingVertical: layout.space }}>
            <T kind="sub" color={c.caption} center>
                {day}
            </T>
        </View>
    ) : null

    const suggestionCards = suggestions?.map(({ source, rule, moved }) => {
        const active = props.suggestionAction?.id === source.id ? props.suggestionAction : undefined
        return (
            <SuggestedRule
                key={rule.id + rule.status}
                rule={rule}
                text={moved ? '' : source.text}
                disabled={props.cardDisabled}
                busy={active?.busy}
                error={active?.error}
                choose={(intent) => actions.chooseCard(source, intent)}
            />
        )
    })

    const fixLines = fixRows?.map((fix) => (
        <SkillFixLine
            key={fix.id}
            bot={name}
            fix={fix}
            fixes={fixes}
            messages={messages}
            openSkill={actions.openSkill}
            openMessage={actions.openFixMessage}
        />
    ))

    const dreamLines = dreamRows?.map((dream) => (
        <DreamLine
            key={dream.id}
            bot={name}
            dream={dream}
            dreams={dreams}
            openMessage={actions.openDreamMessage}
        />
    ))

    if (!group) {
        return (
            <>
                {divider}
                <SingleMessage
                    {...props}
                    message={item}
                    index={position}
                    marks={props.marks}
                />
                {props.thread.isMain && !props.thread.isShared && !item.edited && item.owned && item.role === 'user' && (
                    <SteeringCard key={item.id} message={item} messages={messages} request={props.request} thread={props.thread.id} />
                )}
                {suggestionCards}
                {fixLines}
                {dreamLines}
            </>
        )
    }

    const calls = group.reduce((sum, m) => sum + m.tools.length, 0)
    const title = calls + ' tool calls'
    return (
        <View>
            {divider}
            <Button
                title={title}
                expanded={expanded}
                style={[s.row, { alignSelf: 'flex-start', paddingHorizontal: layout.small }]}
                press={() => actions.toggleTools(item.id)}
            >
                <Icon name="Controls" size={layout.smallIcon} color={c.sub} />
                <T kind="sub">{title}</T>
                <View style={{ transform: [{ rotate: expanded ? '90deg' : '0deg' }] }}>
                    <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                </View>
            </Button>
            {expanded &&
                group.map((m, i) => (
                    <View key={m.id}>
                        <SingleMessage
                            {...props}
                            message={m}
                            index={position + i}
                            marks={props.groupMarks?.[i]}
                        />
                    </View>
                ))}
            {suggestionCards}
            {fixLines}
            {dreamLines}
        </View>
    )
})

function SingleMessage({
    message: m,
    index,
    marks,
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
    timeFormat,
    toolCalls,
    loading,
    sending,
    fileBusy,
    draftReady,
    blocked,
    cardDisabled,
    canSpeak,
    speechBlocked,
    playingMessageId,
    matchHere,
    replyId,
    chosenHere,
    choosingRef,
    returnActionRef,
    matchPlace,
    cardAction,
    cardResponse,
    cardLocks,
    deferCards,
    liveHandoffTools,
    run,
    actions,
}: ChatMessageItemProps & { message: Message; index: number; marks?: Marks }) {
    const c = useTheme()
    const desktop = c.desktop
    const current = !!marks?.current
    const outreach = outreachFor(m)
    const activeAction = cardAction?.id === m.id ? cardAction : undefined
    const cardControls = {
        disabled: cardDisabled,
        busy: activeAction?.busy,
        error: activeAction?.error,
        choose: (intent: Decision) => actions.chooseCard(m, intent),
    }
    const previewQuote = quoteDraft(m)
    const user = m.role === 'user'
    const mine = user && m.owned
    const bubble = mine && (!document || quiet)
    const showAuthor = (!bubble && (!quiet || m.role !== 'assistant' || !!outreach)) || thread.isShared
    const readingAloud = playingMessageId === m.id
    const contextual = quiet && !m.pending && !m.edited && !readingAloud && (m.versions?.length ?? 0) < 2
    const delegation = { request, bots, thread: thread.id, open: actions.openWork }
    const calls = toolCalls === 'Verbose' ? shownCalls(m) : undefined

    const exchange = m.handoffs?.[0]
    if (exchange?.step && m.handoffs?.length === 1 && !m.text && !m.files.length && !m.tools.length) {
        return (
            <FoundIn marks={marks} place={matchPlace}>
                <View style={{ maxWidth: measure }}>
                    <ExchangeLine item={exchange} index={0} at={m.createdAt} timeFormat={timeFormat}
                        bots={bots} open={actions.openWork} />
                </View>
            </FoundIn>
        )
    }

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
            ) : (
                <TimestampLabel at={m.createdAt} format={timeFormat} />
            )}
            {m.edited && <T kind="sub">  Edited</T>}
            {(m.versions?.length ?? 0) > 1 && <T kind="sub">  {m.versions!.length} versions</T>}
            {desktop && canCopy(m) && <Copy text={m.text} label="Copy" disabled={sending || fileBusy} />}
            {previewQuote && (
                <Button
                    title="Quote message"
                    style={bubble ? undefined : { flexDirection: 'row', gap: 6, paddingHorizontal: 9 }}
                    disabled={sending || fileBusy || !draftReady}
                    press={() => actions.quoteMessage(previewQuote)}
                >
                    <Icon name="Reply" size={18} color={c.sub} />
                    {!bubble && <T kind="sub">Reply</T>}
                </Button>
            )}
            {m.role === 'assistant' && canCopy(m) && canSpeak && (
                <SpeechButton
                    title={readingAloud ? 'Stop reading' : 'Read aloud'}
                    disabled={speechBlocked}
                    press={() => actions.toggleReadAloud(m, readingAloud)}
                >
                    <Icon name={readingAloud ? 'Stop' : 'Speaker'} color={readingAloud ? c.live : c.sub} />
                </SpeechButton>
            )}
            <View>
                <Button
                    ref={(node) => {
                        if (node && returnActionRef.current === m.id) {
                            returnActionRef.current = undefined
                            focusControl(node)
                        }
                    }}
                    title={
                        'Message actions, ' +
                        (mine ? 'your message' : user ? 'shared message' : 'reply') +
                        ' ' +
                        (index + 1)
                    }
                    disabled={sending || fileBusy}
                    press={() => actions.openMessageActions(m.id)}
                    hold={() => actions.openMessageActions(m.id)}
                    icon={desktop ? undefined : '…'}
                >
                    {desktop && (
                        <View style={s.row}>
                            <Icon name="More" color={c.sub} size={desktop.text.sub.fontSize} />
                            <T kind="sub">More</T>
                        </View>
                    )}
                </Button>
            </View>
        </MessageActions>
    )

    const cards = deferCards ? undefined : m.cards

    return (
        <FoundIn marks={marks} place={matchPlace}>
            <MessageRow
                quiet={contextual}
                ref={(node) => {
                    if (!node || !chosenHere || !choosingRef.current) return
                    choosingRef.current = false
                    focusControl(node)
                }}
                {...(Platform.OS === 'web' && chosenHere ? { tabIndex: -1 as const } : {})}
                {...((Platform.OS === 'web' || Platform.OS === 'windows') && !sending && !fileBusy
                    ? {
                          onContextMenu: (event: MessageContextEvent) => {
                              if (
                                  Platform.OS === 'web' &&
                                  (event.target?.closest('a,textarea,input') ||
                                      event.target?.ownerDocument?.getSelection?.()?.toString())
                              )
                                  return
                              event.preventDefault()
                              actions.openMessageActions(m.id)
                          },
                          // Windows has no context menu event. It reports the right button on its own.
                          onAuxClick: (event: { nativeEvent: { button: number } }) => {
                              if (Platform.OS === 'windows' && event.nativeEvent.button === 2)
                                  actions.openMessageActions(m.id)
                          },
                          onKeyDown: (event: {
                              nativeEvent: { key: string; shiftKey?: boolean }
                              preventDefault(): void
                          }) => {
                              if (event.nativeEvent.key !== 'F10' || !event.nativeEvent.shiftKey) return
                              event.preventDefault()
                              actions.openMessageActions(m.id)
                          },
                      }
                    : {})}
                style={{
                    alignSelf: bubble ? 'flex-end' : 'stretch',
                    maxWidth: bubble ? '85%' : measure ?? '100%',
                    gap: bubble ? 4 : 1,
                    paddingVertical: quiet ? 0 : layout.gap,
                    outlineColor: c.sub,
                }}
            >
                {current && <FindRing />}
                {matchHere && (
                    <T color={c.live} kind="name">
                        {replyId ? 'Quoted message' : 'Selected message'}
                    </T>
                )}
                {showAuthor && (!thread.isYours || user) && (
                    <View
                        style={[
                            s.row,
                            { gap: layout.gap, flexWrap: 'wrap' },
                            bubble && { alignSelf: 'flex-end' },
                        ]}
                    >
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
                            : {
                                  paddingLeft:
                                      width > 440 && !document
                                          ? (desktop?.portrait ?? layout.portrait) + layout.gap
                                          : layout.tiny,
                                  gap: desktop?.gap ?? 6,
                              }
                    }
                >
                    {m.pageQuote && (
                        <Button
                            title={'Open page ' + m.pageQuote.title}
                            disabled={loading}
                            press={() => actions.openKeptPage?.(m.pageQuote!.id)}
                            style={{ alignItems: 'stretch', paddingHorizontal: 0, paddingVertical: 4 }}
                        >
                            <View style={[s.row, { gap: 7 }]}>
                                <Icon name="File" size={18} color={c.sub} />
                                <View style={s.fill}>
                                    <T one kind="name">
                                        {m.pageQuote.title}
                                    </T>
                                    {m.pageQuote.excerpt ? <T kind="sub" one>{m.pageQuote.excerpt}</T> : null}
                                </View>
                            </View>
                        </Button>
                    )}
                    {m.quote && (
                        <Button
                            title={
                                'Open quoted message from ' +
                                (m.quote.author || 'the conversation') +
                                ': ' +
                                (m.quote.text || 'Attachment')
                            }
                            disabled={loading}
                            press={() => actions.openQuote(m.quote!.id, m.id)}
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
                    {!!m.text && (
                        <Reply
                            history
                            format={!user}
                            copy={canCopy(m)}
                            text={m.text}
                            blocks={m.blocks}
                            skills={m.skills}
                            bots={m.skills && bots}
                            openBot={m.skills && actions.openBot}
                            openSkill={m.skills && actions.openSkill}
                        />
                    )}
                    {m.files.map((f, i) => (
                        <Button
                            title={'Open ' + f.name}
                            key={f.id}
                            press={() => actions.openFile(f)}
                            style={[s.row, { justifyContent: 'flex-start', paddingHorizontal: 0 }]}
                        >
                            <Icon name="File" color={c.intent} />
                            <View style={{ flexShrink: 1 }}>
                                <FoundWords color={c.intent} one part={filePart(i)} text={f.name} />
                            </View>
                        </Button>
                    ))}
                    {m.tools.map((t, i) =>
                        calls ? (
                            <ToolCallLine key={i + ':' + calls[i].id} call={calls[i]} part={toolPart(i)} />
                        ) : (
                            <FoundWords
                                kind={t.includes(' ') ? 'sub' : 'mono'}
                                key={i}
                                one
                                part={toolPart(i)}
                                text={t}
                            />
                        ),
                    )}
                    {m.pages?.map(item => (
                        <Button
                            key={item.id}
                            title={'Open ' + item.title}
                            press={() => actions.openKeptPage?.(item.id)}
                            style={[s.row, { justifyContent: 'flex-start', paddingHorizontal: 0 }]}
                        />
                    ))}
                    {m.lookups?.map((item, i) => (
                        <LookupCard
                            key={item.toolCallId}
                            index={i}
                            item={item}
                            request={request}
                            openPage={actions.openPage}
                            openMessage={actions.openMessage}
                        />
                    ))}
                    {m.chatNotes?.map(note => <ChatNoteLine key={note.call} note={note} request={request} />)}
                    {m.connectOffers?.map((offer) => (
                        <ConnectCard
                            key={offer.toolCallId}
                            offer={offer}
                            request={request}
                            manage={manage}
                        />
                    ))}
                    {m.proposals?.map((item) => (
                        <ProposeCard
                            key={item.toolCallId}
                            proposal={item.proposal}
                            bot={name}
                            request={request}
                            manage={manage}
                            waiting={false}
                            connection={item.connection}
                            answer={() => undefined}
                        />
                    ))}
                    {cards?.map((card, i) => {
                        const state = cardResponse?.call === card.toolCallId ? cardResponse : undefined
                        return (
                            <AgentCardView
                                key={card.toolCallId}
                                card={card}
                                index={i}
                                locked={cardLocks?.[i]}
                                disabled={blocked}
                                sending={state?.busy}
                                error={state?.error}
                                send={(answer) => actions.answerCard(m, card, answer)}
                            />
                        )
                    })}
                    {m.skillAnswers?.map((answer) => (
                        <AnsweredSkill
                            key={answer.toolCallId}
                            answer={answer}
                            openSkill={actions.openSkill}
                        />
                    ))}
                    {m.handoffs?.map((item, i) => {
                        const source = item.source
                        const liveWork =
                            source && source.run === run && item.outcome === 'running'
                                ? liveHandoffTools?.find((tool) => tool.toolCallId === source.call)?.handoff
                                : undefined
                        return (
                            <Delegation
                                key={source?.call ?? item.target?.run}
                                index={i}
                                item={liveWork ? { ...liveWork, source } : item}
                                {...delegation}
                            />
                        )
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
                    {outreach && (
                        <Outreach
                            card={outreach}
                            settings={
                                outreach.introduction &&
                                bot && <Initiative openSource={actions.openDreamMessage} bot={bot} request={request} label="Settings" />
                            }
                            {...cardControls}
                        />
                    )}
                    {outreach && !thread.isShared && (
                        <WhyThis request={request} message={m.id} openSource={actions.openDreamMessage} />
                    )}
                </View>
                {quiet && buttons}
            </MessageRow>
        </FoundIn>
    )
}
