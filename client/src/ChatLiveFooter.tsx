import React, { useRef, useState } from 'react'
import { View } from 'react-native'
import AgentCardView from './AgentCard'
import type { AgentCard } from './agentCards'
import { ApprovalDetails } from './ApprovalDetails'
import type { Activity, Bot, Message, Request, Thread } from './client'
import { AskAboutNote, ChatNoteLine } from './ChatNoteLine'
import ConnectCard from './ConnectCard'
import { SuggestedRule } from './ConversationCard'
import type { Decision, PlacedSuggestion } from './conversationDecisions'
import type { Marks } from './conversationFind'
import { liveExchanges } from './botExchanges'
import { Delegation, ExchangeLine, type WorkSelection } from './Delegation'
import DreamLine, { DreamsUnread } from './DreamLine'
import type { Dream } from './dreams'
import { FindRing, type CardActionState } from './ChatMessageItem'
import { FoundIn } from './findMarks'
import type { MatchPlace } from './findPlatform'
import LiveScreen from './LiveScreen'
import LookupCard, { type LookupLinks } from './LookupCard'
import PrivateInputCard from './PrivateInputCard'
import { requestsInput } from './privateInput'
import type { Pose } from './poses'
import ProposeCard from './ProposeCard'
import { readProposal } from './proposal'
import Reply from './Reply'
import { liveCards, showLiveCards, waitingForReply } from './richHistory'
import { needsSandboxInput } from './screenAccess'
import { screenStep } from './screenSteps'
import SkillFixLine, { FixesUnread } from './SkillFixLine'
import SkillProposal from './SkillProposal'
import { proposesSkill, type SkillFix } from './skillProposals'
import { layout, useTheme } from './theme'
import { TimestampLabel } from './TimestampLabel'
import { Button, Face, s, T } from './ui'
import type { Dreams } from './useDreams'
import type { SkillFixes } from './useSkillFixes'

type Props = {
    older: boolean
    canLoadNewer: boolean
    loading: boolean
    onLoadNewer: () => void
    run?: string
    activity?: Activity
    reconnecting: boolean
    approval?: Activity['tools'][number]
    working?: Activity['tools'][number]
    paused?: boolean
    pose: Pose
    bot?: Bot
    bots: Bot[]
    name: string
    thread: Thread
    change: object
    obscured: boolean
    request: Request
    manage: boolean
    workOpen: boolean
    expandedCall: boolean
    sending: boolean
    liveText: string
    liveMarks?: Marks
    matchPlace: React.RefObject<MatchPlace | undefined>
    messages: Message[]
    deferredCards: AgentCard[]
    suggestions: PlacedSuggestion[]
    cardAction?: CardActionState
    cardDisabled: boolean
    chooseCard: (message: Message, intent: Decision) => void
    endFixes: SkillFix[]
    fixes: SkillFixes
    endDreams: Dream[]
    dreams: Dreams
    notice: string
    openSkill: (id?: string) => void
    openPage: LookupLinks['openPage']
    openMessage: LookupLinks['openMessage']
    openWaiting: () => void
    openWork: (work: WorkSelection) => void
    openFixMessage: (target: string) => void
    openDreamMessage: (place: { threadId: string; messageId: string }) => void
    answerApproval: (call: string, approve: boolean, for15Minutes?: boolean, always?: boolean) => void
    onFooterHeight: (height: number) => void
    onLiveReplyLayout: (y: number, height: number) => void
}

export default React.memo(function ChatLiveFooter({
    older,
    canLoadNewer,
    loading,
    onLoadNewer,
    run,
    activity,
    reconnecting,
    approval,
    working,
    paused,
    pose,
    bot,
    bots,
    name,
    thread,
    change,
    obscured,
    request,
    manage,
    workOpen,
    expandedCall,
    sending,
    liveText,
    liveMarks,
    matchPlace,
    messages,
    deferredCards,
    suggestions,
    cardAction,
    cardDisabled,
    chooseCard,
    endFixes,
    fixes,
    endDreams,
    dreams,
    notice,
    openSkill,
    openPage,
    openMessage,
    openWork,
    openWaiting,
    openFixMessage,
    openDreamMessage,
    answerApproval,
    onFooterHeight,
    onLiveReplyLayout,
}: Props) {
    const c = useTheme()
    const groupY = useRef(0)
    const [privateVisible, setPrivateVisible] = useState(false)
    const input = activity?.tools.find(tool =>
        !tool.helperId && requestsInput(tool.toolName) && (tool.state === 'approved' || tool.state === 'running'))
    const requester = (id?: string) => id ? bots.find(bot => bot.id === id)?.name ?? 'Another bot' : name
    const delegation = { request, bots, thread: thread.id, open: openWork }
    const cards = liveCards(activity?.tools, messages, deferredCards)
    const drawCards = showLiveCards(run, liveText, cards)
    const workingTitle =
        working && (screenStep(working.toolName, working.arguments) ?? working.title)
    const liveCardViews = drawCards
        ? cards.map((card) => (
              <AgentCardView key={card.toolCallId} card={card} pending={waitingForReply} />
          ))
        : null

    const liveReply = !!liveText && (
        <FoundIn marks={liveMarks} place={matchPlace}>
            <View
                testID="live-reply"
                onLayout={(event) => {
                    if (!run) return
                    const { y, height } = event.nativeEvent.layout
                    onLiveReplyLayout(groupY.current + y, height)
                }}
            >
                {liveMarks?.current && <FindRing />}
                <Reply text={liveText} streaming />
            </View>
        </FoundIn>
    )

    return (
        <View onLayout={(event) => onFooterHeight(event.nativeEvent.layout.height)}>
            {older ? (
                canLoadNewer && (
                    <Button title="Newer messages" disabled={loading} press={onLoadNewer} />
                )
            ) : run ? (
                <View
                    style={s.group}
                    onLayout={(event) => {
                        groupY.current = event.nativeEvent.layout.y
                    }}
                >
                    {(!privateVisible || approval || reconnecting) && <View style={s.row}>
                        {bot && <Face
                            bot={bot}
                            size={layout.identity}
                            pose={pose}
                            working={!approval && !reconnecting && !workOpen && !expandedCall}
                        />}
                        <View style={s.fill} accessibilityLiveRegion="polite">
                            <T kind="name">
                                {reconnecting
                                    ? 'Reconnecting…'
                                    : approval
                                      ? 'Approval needed'
                                      : workingTitle || 'Working…'}
                            </T>
                        </View>
                    </View>}
                    {liveExchanges(run, activity?.tools ?? [], messages).map(({ item, key, at }) =>
                        <ExchangeLine key={key} item={item} at={at} bots={bots} open={openWork} />
                    )}
                    {liveReply}
                    <LiveScreen
                        key={run}
                        tools={activity?.tools ?? []}
                        request={request}
                        heading={workingTitle}
                        paused={paused}
                    />
                    {liveCardViews}
                    {activity?.tools.map((tool) => {
                        if (tool.chatNote && !messages.some(m => m.chatNotes?.some(n => n.call === tool.toolCallId)))
                            return <ChatNoteLine key={tool.toolCallId} note={tool.chatNote} request={request} />
                        if (
                            tool.handoff && !tool.handoff.started &&
                            !messages.some((m) =>
                                m.handoffs?.some((h) => h.source?.call === tool.toolCallId),
                            )
                        )
                            return (
                                <Delegation
                                    key={tool.toolCallId}
                                    {...delegation}
                                    item={{ ...tool.handoff, source: { run, call: tool.toolCallId } }}
                                />
                            )
                        if (
                            tool.lookup &&
                            !messages.some((m) =>
                                m.lookups?.some((item) => item.toolCallId === tool.toolCallId),
                            )
                        )
                            return (
                                <LookupCard
                                    key={tool.toolCallId}
                                    item={tool.lookup}
                                    request={request}
                                    openPage={openPage}
                                    openMessage={openMessage}
                                />
                            )
                        if (
                            proposesSkill(tool.toolName) &&
                            (tool.approvalRequestedAt || tool.state === 'awaiting_approval') &&
                            !messages.some((m) =>
                                m.skillAnswers?.some((answer) => answer.toolCallId === tool.toolCallId),
                            )
                        )
                            return (
                                <SkillProposal
                                    key={tool.toolCallId}
                                    call={tool.toolCallId}
                                    bot={requester(tool.helperId)}
                                    request={request}
                                    waiting={tool.state === 'awaiting_approval'}
                                    openSkill={openSkill}
                                    drafts={fixes.drafts}
                                />
                            )
                        if (
                            tool.connectOffer &&
                            !messages.some((m) =>
                                m.connectOffers?.some((offer) => offer.toolCallId === tool.toolCallId),
                            )
                        )
                            return (
                                <ConnectCard
                                    key={tool.toolCallId}
                                    offer={tool.connectOffer}
                                    request={request}
                                    manage={manage}
                                />
                            )
                        if (
                            (tool.toolName === 'tools.propose_connection' ||
                                tool.toolName === 'tools_propose_connection') &&
                            (tool.state === 'awaiting_approval' || tool.state === 'completed') &&
                            !messages.some((m) =>
                                m.proposals?.some((item) => item.toolCallId === tool.toolCallId),
                            )
                        ) {
                            const proposal = readProposal(tool.arguments)
                            return proposal ? (
                                <ProposeCard
                                    key={tool.toolCallId}
                                    proposal={proposal}
                                    bot={requester(tool.helperId)}
                                    request={request}
                                    manage={manage}
                                    waiting={tool.state === 'awaiting_approval'}
                                    connection={tool.proposedConnection}
                                    answer={(approve) => answerApproval(tool.toolCallId, approve)}
                                />
                            ) : null
                        }
                        return null
                    })}
                    {approval?.noteApproval && <AskAboutNote note={approval.noteApproval} disabled={sending}
                        answer={(approve, always) => answerApproval(approval.toolCallId, approve, false, always)} />}
                    {approval && needsSandboxInput(approval.toolName) ? (
                        <View style={[s.panel, { backgroundColor: c.panel }]}>
                            <T kind="name">{approval.title}</T>
                            <T kind="sub">Requested by {requester(approval.helperId)}</T>
                            <Button title="Open waiting requests" press={openWaiting} />
                        </View>
                    ) : approval && !approval.noteApproval &&
                        !proposesSkill(approval.toolName) &&
                        approval.toolName !== 'tools.propose_connection' &&
                        approval.toolName !== 'tools_propose_connection' && (
                        <View style={[s.panel, { backgroundColor: c.panel }]}>
                            <T kind="name">{approval.title}</T>
                            {approval.helperId && <T kind="sub">Requested by {requester(approval.helperId)}</T>}
                            {!!approval.approvalRequestedAt && (
                                <TimestampLabel at={approval.approvalRequestedAt} prefix="Requested " />
                            )}
                            {requestsInput(approval.toolName) && (
                                <T>Approval opens a private form. Enter values only there, never in chat.</T>
                            )}
                            {!!approval.consent && <T>{approval.consent}</T>}
                            {!approval.consent && !!approval.effect && approval.effect !== 'ask' && (
                                <T>{approval.effect}</T>
                            )}
                            <ApprovalDetails
                                key={approval.toolCallId}
                                tool={approval.toolName}
                                raw={approval.arguments}
                            />
                            {approval.canApproveFor15Minutes && (
                                <T kind="sub">
                                    The timer covers this action on this computer, across windows. It
                                    ends when this run stops or after 15 minutes.
                                </T>
                            )}
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                <Button
                                    title="Deny"
                                    disabled={sending}
                                    press={() => answerApproval(approval.toolCallId, false)}
                                />
                                <Button
                                    title="Approve once"
                                    primary
                                    disabled={sending}
                                    press={() => answerApproval(approval.toolCallId, true)}
                                />
                                {approval.canApproveFor15Minutes && (
                                    <Button
                                        title="Approve for 15 minutes"
                                        disabled={sending}
                                        press={() => answerApproval(approval.toolCallId, true, true)}
                                    />
                                )}
                            </View>
                        </View>
                    )}
                </View>
            ) : (
                <>
                    {liveReply}
                    {liveCardViews}
                </>
            )}
            {!thread.isShared && !older && !!thread.id && !!bot && (
                <PrivateInputCard key={thread.id} request={request} thread={thread} name={name} run={run}
                    onVisibility={setPrivateVisible}
                    call={input?.toolCallId} change={change} waiting={activity?.status === 'waiting' && !approval}
                    suspended={!!paused || reconnecting || workOpen || expandedCall || obscured} />
            )}
            {suggestions.map(({ source, rule }) => {
                const active = cardAction?.id === source.id ? cardAction : undefined
                return (
                    <SuggestedRule
                        key={rule.id + rule.status}
                        rule={rule}
                        text=""
                        disabled={cardDisabled}
                        busy={active?.busy}
                        error={active?.error}
                        choose={(intent) => chooseCard(source, intent)}
                    />
                )
            })}
            {endFixes.map((fix) => (
                <SkillFixLine
                    key={fix.id}
                    bot={name}
                    fix={fix}
                    fixes={fixes}
                    messages={messages}
                    openSkill={openSkill}
                    openMessage={openFixMessage}
                />
            ))}
            {fixes.failed && <FixesUnread retry={fixes.retry} />}
            {endDreams.map((dream) => (
                <DreamLine
                    key={dream.id}
                    bot={name}
                    dream={dream}
                    dreams={dreams}
                    openMessage={openDreamMessage}
                />
            ))}
            {dreams.failed && <DreamsUnread retry={dreams.retry} />}
            {!!notice && <T kind="sub">{notice}</T>}
        </View>
    )
})
