import { Inspector } from './ScreenNavigation'
import React, { useEffect, useRef, useState } from 'react'
import { AppState, Platform, SafeAreaView, ScrollView, View } from 'react-native'
import type { Bot, History, Request } from './client'
import { checkWork, isHandoff, type Handoff, type Work } from './richHistory'
import type { ActivityToolView } from './runDetail'
import { workLabel, type OpenWork } from './delegatedProgress'
import { delegatedWatchFailed, delegatedWatchUnavailable, watchDelegatedWork } from './delegatedWatch'
import { focusControl, Pending } from './Feedback'
import { FoundWords, useCurrentMatch } from './findMarks'
import { inWork, workPart } from './findText'
import { isRetryable } from './http'
import { isNearEnd } from './reading'
import { exchangeTitle } from './botExchanges'
import type { ChatPreferences } from './typing'
import { TimestampLabel } from './TimestampLabel'
import { cardLayout, layout, useTheme } from './theme'
import { Button, Face, Icon, s, T } from './ui'
import AgentCardView from './AgentCard'
import { AnsweredSkill } from './SkillProposal'

export type WorkSelection = OpenWork & { trigger: React.RefObject<React.ComponentRef<typeof View> | null> }

/** A request and its reply can land on different pages or on opposite sides of other work. */
export function ExchangeLine({ item, at, timeFormat, index, bots, open }: {
    item: Handoff
    at?: string
    timeFormat?: ChatPreferences['time']
    index?: number
    bots: Bot[]
    open: (work: WorkSelection) => void
}) {
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const trigger = useRef<React.ComponentRef<typeof View>>(null)
    const { target, source, outcome } = item
    const request = item.step === 'request'
    const peer = item.from ?? item.peer ?? bots.find(b => b.id === target?.bot)?.name ?? 'Another bot'
    const title = exchangeTitle(item, peer)
    const text = request ? item.task : outcome === 'done' ? item.answer : undefined
    const part = index === undefined ? undefined : workPart(index, request ? 'task' : 'answer')
    const match = useCurrentMatch()
    const searching = !!match && match.part === part
    const long = text && (text.length > 280 || text.split('\n', 6).length > 5)
    const failed = !request && outcome === 'failed'
    const inspect = target && (request || item.cut)
    return (
        <View style={{ gap: layout.small, paddingVertical: layout.small }}>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <View style={{ flexShrink: 1 }}>
                    <T kind="name" color={failed ? c.error : c.delegation}>{title}</T>
                </View>
                {at && <TimestampLabel at={at} format={timeFormat} />}
                {request && (outcome === 'running' || outcome === 'waiting') &&
                    <T kind="sub" color={workColor(c, outcome)}>{workLabel(outcome)}</T>}
            </View>
            {!!text && <FoundWords select part={part} text={text} lines={long && !expanded ? 5 : undefined} />}
            {(inspect || long) && <View style={[s.row, { flexWrap: 'wrap' }]}>
                {long && !searching && <Button title={(expanded ? 'Show less of ' : 'Show more of ') + title}
                    expanded={expanded} press={() => expand(!expanded)}>
                    <T color={c.intent} kind="sub">{expanded ? 'Show less' : 'Show more'}</T>
                </Button>}
                {inspect && <Button ref={trigger} title={'Open delegated work for ' + title}
                    press={() => open({ target, outcome, source, trigger })}>
                    <T color={c.intent} kind="sub">{item.cut ? 'Read full work' : 'Inspect work'}</T>
                </Button>}
            </View>}
        </View>
    )
}

export function Delegation({ item, index, bots, request, thread, open }: {
    item: Handoff
    /** Its place in the message, for find. Live work is not searched yet. */
    index?: number
    bots: Bot[]
    request: Request
    thread: string
    open: (work: WorkSelection) => void
}) {
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const [resolved, setTarget] = useState<Work>()
    const target = item.target ?? resolved
    const [checking, check] = useState(false)
    const [error, report] = useState('')
    const bot = bots.find(b => b.id === (target?.bot ?? item.bot))
    const title = item.from ? item.from + ' asked' : bot ? 'Asked ' + bot.name : 'Delegated work'
    const failed = item.outcome === 'failed'
    const trigger = useRef<React.ComponentRef<typeof View>>(null)
    async function findWork() {
        if (checking || !item.source || target) return
        check(true)
        report('')
        const { run, call } = item.source
        try {
            const log = await request<ActivityToolView[]>('activity', { thread, run, delegated: true })
            const tool = log.find(row => row.depth === 0 && row.toolCallId === call && isHandoff(row.toolName))
            if (!tool?.target || tool.target.thread === thread || (item.bot && item.bot !== tool.target.bot)) {
                if (!failed) report('There’s no work conversation to open.')
                return
            }
            setTarget(tool.target)
        } catch {
            report('Couldn’t check the delegated work.')
        } finally {
            check(false)
        }
    }
    function showDetails() {
        void findWork()
        expand(true)
    }
    const match = useCurrentMatch()
    const showMatch = React.useEffectEvent(() => {
        if (match && index !== undefined && inWork(match.part, index) && !expanded) showDetails()
    })
    useEffect(() => showMatch(), [match?.landing])
    const part = (field: 'task' | 'answer') => index === undefined ? undefined : workPart(index, field)
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <Button expanded={expanded} title={(expanded ? 'Hide details for ' : 'Show details for ') + title}
                style={{ alignItems: 'stretch', paddingHorizontal: 0 }}
                press={() => expanded ? expand(false) : showDetails()}>
                <View style={s.row}>
                    {!item.from && bot && <Face bot={bot} size={c.density?.control.pointer} />}
                    <View style={s.fill}><T kind="name">{title}</T></View>
                    <T kind="sub" color={workColor(c, item.outcome)}>{workLabel(item.outcome)}</T>
                    <Icon name={expanded ? 'Shrink' : 'Expand'} color={c.sub} />
                </View>
                {!expanded && <FoundWords lines={2} part={part(item.answer ? 'answer' : 'task')}
                    text={item.answer || item.task} />}
            </Button>
            {expanded && (
                <>
                    <T kind="sub">Task</T>
                    <FoundWords select part={part('task')} text={item.task} />
                    {!!item.answer && <>
                        <T kind="sub">{failed ? 'What went wrong' : 'Answer'}</T>
                        <FoundWords select part={part('answer')} text={item.answer} />
                    </>}
                    {item.cut && <T kind="sub">Open the delegated work to read the full answer.</T>}
                    {checking && <T kind="sub">Checking delegated work…</T>}
                    {!!error && <View accessibilityRole="alert"><T color={c.error}>{error}</T></View>}
                    {!!error && <Button title="Check again" press={findWork} />}
                    {target && <Button ref={trigger} title="Open delegated work"
                        press={() => open({ target, outcome: item.outcome, source: item.source, trigger })}
                        style={[s.row, { backgroundColor: c.card }]}>
                        <T kind="name" color={c.intent}>Open delegated work</T>
                        <Icon name="Next" color={c.intent} />
                    </Button>}
                </>
            )}
        </View>
    )
}

function workColor(c: ReturnType<typeof useTheme>, outcome: string) {
    if (outcome === 'failed') return c.error
    if (outcome === 'done') return c.success
    if (outcome === 'waiting') return c.warning
    return outcome === 'running' ? c.delegation : c.sub
}

export function DelegatedWork({ request, target, close, bot, outcome, reconnecting }: {
    request: Request; target: Work; close: () => void; bot?: Bot; outcome: string; reconnecting: boolean
}) {
    const c = useTheme()
    const [history, show] = useState<History>()
    const [error, report] = useState('')
    const [revision, refresh] = useState(0)
    const [before, page] = useState<string>()
    const [loading, wait] = useState(true)
    const [active, foreground] = useState(AppState.currentState === 'active')
    const [away, setAway] = useState(false)
    const follow = useRef(true)
    const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const back = useRef<React.ComponentRef<typeof View>>(null)
    const reading = useRef(false)
    const watching = !before && outcome === 'running'
    useEffect(() => {
        const listener = AppState.addEventListener('change', state => foreground(state === 'active'))
        return () => listener.remove()
    }, [])
    useEffect(() => {
        if (!active) return
        let current = true
        let stop: (() => void) | undefined
        wait(true)
        report('')
        const onError = (message: string, recoverable: boolean) => {
            if (!current) return
            if (!recoverable) {
                show(undefined)
                follow.current = !before
                setAway(false)
            }
            report(message)
            wait(false)
        }
        const onHistory = (result: History) => {
            if (!current) return
            try {
                show(checkWork(target, result))
                report('')
                wait(false)
            } catch {
                stop?.()
                onError(delegatedWatchUnavailable, false)
            }
        }
        if (watching) {
            // A manual reload during an automatic read can use the response already on its way.
            const read: Request = async <T,>(action: string, args?: Parameters<Request>[1]) => {
                reading.current = true
                try {
                    return await request<T>(action, args)
                } finally {
                    if (current) reading.current = false
                }
            }
            stop = watchDelegatedWork({ request: read, thread: target.thread, onHistory, onError })
        } else {
            request<History>('history', { thread: target.thread, delegated: true, before })
                .then(onHistory)
                .catch(reason => onError([401, 403, 404].includes(reason?.status)
                    ? delegatedWatchUnavailable : delegatedWatchFailed, isRetryable(reason)))
        }
        return () => {
            current = false
            reading.current = false
            stop?.()
        }
    }, [request, target, before, revision, watching, active])

    function reload() {
        wait(true)
        if (!reading.current) refresh(n => n + 1)
    }
    function navigate(cursor?: string) {
        focusControl(back.current)
        follow.current = !cursor
        setAway(false)
        show(undefined)
        page(cursor)
    }
    function latest() {
        if (before) return navigate()
        focusControl(scroll.current)
        follow.current = true
        setAway(false)
        scroll.current?.scrollToEnd({ animated: false })
    }
    const messages = history?.messages.filter(m => !m.withheld &&
        (m.text || m.tools.length || m.files.length || m.cards?.length || m.handoffs?.length || m.skillAnswers?.length))
    const reconnect = outcome === 'running' && reconnecting
    const live = watching && active && !!history && !loading && !error && !reconnect
    return (
        <Inspector visible onRequestClose={close} presentationStyle="pageSheet"
            onShow={() => focusControl(back.current)}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button ref={back} title="Close delegated work" icon="‹" press={close} />
                    {bot && <Face bot={bot} working={live} size={c.density?.control.pointer} />}
                    <View style={s.fill}>
                        <T kind="name" lines={2}>{bot?.name ?? 'Delegated work'}</T>
                        <View accessibilityLiveRegion="polite" style={[s.row, { flexWrap: 'wrap', gap: cardLayout.space }]}>
                            <T kind="sub" color={reconnect ? c.warning : workColor(c, outcome)}>
                                {reconnect ? 'Reconnecting…' : workLabel(outcome)}
                            </T>
                            <T kind="sub">{loading && history ? 'Refreshing…' : 'Read only'}</T>
                        </View>
                    </View>
                    <Button title="Reload delegated work" icon="↻" disabled={loading || !active} press={reload} />
                </View>
                {!!error && <View style={s.page} accessibilityRole="alert"><T color={c.error}>{error}</T></View>}
                <ScrollView key={before} ref={scroll} contentContainerStyle={s.page}
                    accessibilityLabel="Delegated work history"
                    {...(Platform.OS === 'web' ? { tabIndex: 0 as const } : {})}
                    onScroll={({ nativeEvent: { contentSize, layoutMeasurement, contentOffset } }) => {
                        if (before) return
                        follow.current = isNearEnd(contentSize.height, layoutMeasurement.height, contentOffset.y)
                        setAway(!follow.current)
                    }}
                    onContentSizeChange={() => {
                        if (follow.current && history) scroll.current?.scrollToEnd({ animated: false })
                    }}>
                    {loading && !history && <Pending>Loading delegated work…</Pending>}
                    {history?.hasEarlier && history.messages.length > 0 &&
                        <Button title="Earlier work" press={() => navigate(history.messages[0].id)} />}
                    {history && !messages?.length && <T>{watching
                        ? 'Waiting for the first message.' : 'No messages yet. Reload the work to check again.'}</T>}
                    {messages?.map(message => (
                        <View key={message.id} style={s.group}>
                            <T kind="sub">{message.role === 'user' ? 'Task' : bot?.name ?? 'Bot'}</T>
                            {!!message.text && <T select>{message.text}</T>}
                            {message.files.map(file => <T key={file.id} select>{file.name}</T>)}
                            {message.tools.map((tool, i) => <T key={i} kind="mono" one select>{tool}</T>)}
                            {message.cards?.map(card => <AgentCardView key={card.toolCallId} card={card} />)}
                            {message.skillAnswers?.map(answer => <AnsweredSkill key={answer.toolCallId} answer={answer} />)}
                            {message.handoffs?.map((work, i) => (
                                <View key={i} style={s.group}>
                                    <T kind="sub">Delegated task</T>
                                    <T select>{work.task}</T>
                                    {!!work.answer && <T select>{work.answer}</T>}
                                </View>
                            ))}
                        </View>
                    ))}
                </ScrollView>
                {(before || away) && <Button title="Latest work" press={latest} />}
            </SafeAreaView>
        </Inspector>
    )
}
