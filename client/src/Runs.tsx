import { Inspector } from './ScreenNavigation'
import { TimestampLabel, useTimestamp } from './TimestampLabel'
import { requestsInput } from './privateInput'
import { reviewInChat } from './chatNotes'
import { ApprovalDetails } from './ApprovalDetails'
import React, { useEffect, useState } from 'react'
import { focusControl, Pending as Progress } from './Feedback'
import { FlatList, SafeAreaView, ScrollView, View } from 'react-native'
import { failure, type Request, type Thread, type Bot } from './client'
import { Button, Face, Problem, T, s } from './ui'
import {
    price,
    runActive,
    runFilter,
    runReasonText,
    runStatusName,
    statusName,
    toolDetail,
    toolIsOpen,
    toolOutcomeText,
    toolOutputLabel,
    toolStateName,
    type Filter,
    type Totals,
} from './runActivity'
import { isSandboxHandover } from './screenAccess'
import { Confirmation } from './AutomationControls'
import ScreenRequest from './ScreenRequest'
import SecretRequest from './SecretRequest'
import SkillProposal from './SkillProposal'
import { proposesSkill } from './skillProposals'
import type { WaitingCallView as Call } from './runDetail'
import { useTheme } from './theme'
import { useWheelHeld } from './wheel'

type RowInfo = {
    id: string
    threadId: string
    status: string
    startedAt?: string
    finishedAt?: string
    statusReason?: string
    error?: { message: string }
}
type Summary = RowInfo & { rootRunId: string; attempt: number }
type Run = RowInfo & {
    botId: string
    botName: string
    waitingForCaller: boolean
    asked?: string
    started: string
}
type Page = { runs: Run[]; next?: string }
type Pending = { calls: Call[]; next?: string }
type Usage = { currency: string; own: Totals; tree?: Totals; modelOutputRate?: number }
type Tool = {
    toolCallId: string
    toolName: string
    title: string
    state: string
    preview?: string
    output?: string
    arguments?: string
    effect?: string
    approvedByPerson: boolean
    isError: boolean
    durationMs: number
    depth: number
    outcome?: string
}
type Journal = {
    startWaiting?: boolean
    spaceId: string
    role: string
    bots: Bot[]
    request: Request
    show: (thread: Thread) => void
    close: () => void
}
type Details = {
    id: string
    request: Request
    close: () => void
    show?: (thread: Thread) => void
    retried?: (id: string) => void
}
const controls = { flexDirection: 'row', flexWrap: 'wrap', gap: 5 } as const
export default function Runs({ startWaiting, spaceId, role, request, show, bots, close }: Journal) {
    const c = useTheme()
    const [filter, change] = useState<Filter>(startWaiting ? 'Waiting for me' : 'All'),
        [selected, inspect] = useState<string>()
    const [pages, stack] = useState<string[]>([]),
        [page, loaded] = useState<Page>(),
        [rev, refresh] = useState(0)
    const [error, problem] = useState('')
    const restoreWaiting = React.useRef(false)
    const [waiting, calls] = useState<Pending>(),
        [call, answer] = useState<Call>()
    useEffect(() => {
        loaded(undefined)
        calls(undefined)
    }, [request, filter, pages])
    const [refreshing, setRefreshing] = useState(false)
    function reload() {
        // Never leave old decisions actionable while refreshing the waiting queue.
        calls(undefined)
        refresh((v) => v + 1)
    }
    useEffect(() => {
        let active = true
        problem('')
        setRefreshing(true)
        if (runFilter(filter).waiting) {
            calls(undefined)
            request<Pending>('waiting', { after: pages.at(-1) })
                .then((value) => {
                    if (active) calls(value)
                })
                .catch((e) => {
                    if (active) problem(failure(e))
                }).finally(() => { if (active) setRefreshing(false) })
        } else
            request<Page>('runs', { after: pages.at(-1), ...runFilter(filter) })
                .then((value) => {
                    if (active) loaded(value)
                })
                .catch((e) => {
                    if (active) problem(failure(e))
                }).finally(() => { if (active) setRefreshing(false) })
        return () => {
            active = false
        }
    }, [request, filter, pages, rev])
    const next = waiting?.next ?? page?.next
    function back() {
        if (call) {
            answer(undefined)
            if (call.kind !== 'approval' || proposesSkill(call.toolName)) reload()
        } else if (selected) inspect(undefined)
        else close()
    }
    return (
        <Inspector
            visible
            supportedOrientations={['portrait', 'landscape']}
            presentationStyle="pageSheet"
            onRequestClose={back}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                {call ? (
                    <Decision
                        key={call.id}
                        inChat={reviewInChat(call, spaceId)}
                        role={role}
                        call={call}
                        request={request}
                        show={(thread) => {
                            close()
                            show(thread)
                        }}
                        close={back}
                        settled={() => {
                            restoreWaiting.current = call.kind === 'takeover'
                            answer(undefined)
                            stack([])
                            reload()
                        }}
                    />
                ) : selected ? (
                    <RunDetail
                        id={selected}
                        request={request}
                        close={back}
                        show={(thread) => {
                            close()
                            show(thread)
                        }}
                    />
                ) : (
                    <>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button title="Close runs" icon="×" press={close} />
                            <View style={s.fill}>
                                <T kind="name">Runs</T>
                            </View>
                            <Button title="Reload runs" disabled={refreshing} icon="↻" press={reload} />
                        </View>
                        <View style={[s.page, s.fill]}>
                            <View style={controls}>
                                {(['All', 'Waiting for me', 'Failed'] as const).map((name) => (
                                    <Button
                                        title={name}
                                        key={name}
                                        ref={node => {
                                            if (node && restoreWaiting.current && name === 'Waiting for me') {
                                                restoreWaiting.current = false
                                                focusControl(node)
                                            }
                                        }}
                                        active={filter === name}
                                        press={() => {
                                            change(name)
                                            stack([])
                                        }}
                                    />
                                ))}
                            </View>
                            {!!error && <Problem text={error} retry={reload} />}
                            {refreshing && page && <Progress>Refreshing runs…</Progress>}
                            {waiting ? (
                                <FlatList
                                    data={waiting.calls}
                                    keyExtractor={(item) => item.id}
                                    renderItem={({ item }) => (
                                        <Entry
                                            bot={bots.find((b) => b.id === item.botId)}
                                            name={item.botName}
                                            status={item.kind}
                                            stamp={item.since}
                                            detail={item.toolTitle || item.toolName}
                                            press={() => answer(item)}
                                        />
                                    )}
                                    ListEmptyComponent={<T>Nothing is waiting for you.</T>}
                                />
                            ) : !page ? (
                                !error && <Progress>{runFilter(filter).waiting ? 'Loading requests…' : 'Loading runs…'}</Progress>
                            ) : (
                                <FlatList
                                    data={page.runs}
                                    keyExtractor={(r) => r.id}
                                    renderItem={({ item: r }) => (
                                        <Entry
                                            bot={bots.find((bot) => bot.id === r.botId)}
                                            name={r.botName}
                                            status={r.waitingForCaller ? 'needs you' : r.status}
                                            stamp={r.startedAt}
                                            detail={r.asked || statusName(r.started)}
                                            press={() => inspect(r.id)}
                                        />
                                    )}
                                    ListEmptyComponent={
                                        <T>
                                            {filter === 'Failed'
                                                ? 'No failed runs.'
                                                : 'No runs to show.'}
                                        </T>
                                    }
                                />
                            )}
                            {(pages.length > 0 || next) && (
                                <View style={controls}>
                                    {pages.length > 0 && (
                                        <Button
                                            title="Newer runs" disabled={refreshing}
                                            press={() => stack(pages.slice(0, -1))}
                                        />
                                    )}
                                    {!!next && (
                                        <Button
                                            title="Earlier runs" disabled={refreshing}
                                            press={() => stack([...pages, next])}
                                        />
                                    )}
                                </View>
                            )}
                        </View>
                    </>
                )}
            </SafeAreaView>
        </Inspector>
    )
}
function Numbers({ data, currency, title }: { data: Totals; currency: string; title: string }) {
    const c = useTheme()
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">{title}</T>
            <View style={controls}>
                <T>Input {data.inputTokens.toLocaleString()}</T>
                <T>Output {data.outputTokens.toLocaleString()}</T>
                {!!data.cachedTokens && <T>Cached {data.cachedTokens.toLocaleString()}</T>}
            </View>
            <T>{price(data, currency)}</T>
            {data.leavesOutUnpriced && <T kind="sub">Some calls have no known price.</T>}
            {!!data.uncountedCurrencies && (
                <T kind="sub">Excluded currencies: {data.uncountedCurrencies}</T>
            )}
        </View>
    )
}
function Step({ tool }: { tool: Tool }) {
    const c = useTheme(),
        [open, expand] = useState(false)
    const title = tool.title || tool.toolName
    const label = toolStateName(tool)
    const detail = toolDetail(tool)
    const outcome = toolOutcomeText(tool)
    const failed =
        tool.isError ||
        tool.state === 'failed' ||
        tool.state === 'denied' ||
        tool.state === 'interrupted'
    const color = tool.state === 'running' ? c.live : failed ? c.error : c.sub
    return (
        <View style={{ marginLeft: Math.min(tool.depth, 3) * 12 }}>
            <Button
                title={[title, label, detail].filter(Boolean).join(', ')}
                active={open}
                press={() => expand(!open)}
                style={[s.item, { paddingHorizontal: 2, alignItems: 'flex-start' }]}
            >
                <View style={[s.fill, { gap: 3 }]}>
                    <View style={s.row}>
                        <View style={s.fill}>
                            <T one kind="name">
                                {title}
                            </T>
                        </View>
                        <T kind="sub" color={color}>
                            {label}
                        </T>
                    </View>
                    {!!detail && (
                        <T one kind="sub">
                            {detail}
                        </T>
                    )}
                </View>
            </Button>
            {open && (
                <View style={[s.panel, { backgroundColor: c.panel }]}>
                    <T kind="mono" one select>
                        {tool.toolName}
                    </T>
                    {tool.approvedByPerson && <T>Approved by a person</T>}
                    {tool.durationMs > 0 && <T>{tool.durationMs.toLocaleString()} ms</T>}
                    {!!outcome && <T>{outcome}</T>}
                    {!!tool.arguments && (
                        <>
                            <T kind="name">Arguments</T>
                            <T kind="mono" select>
                                {tool.arguments}
                            </T>
                        </>
                    )}
                    {!!tool.output && (
                        <>
                            <T kind="name">{toolOutputLabel(tool)}</T>
                            <T kind="mono" select>
                                {tool.output}
                            </T>
                        </>
                    )}
                    {!!tool.preview && tool.preview !== tool.output && (
                        <>
                            <T kind="name">Result</T>
                            <T select>{tool.preview}</T>
                        </>
                    )}
                    {!!tool.outcome && !outcome && (
                        <T color={failed ? c.error : c.sub}>{statusName(tool.outcome)}</T>
                    )}
                </View>
            )}
        </View>
    )
}

export function RunDetail({ id, request, close, show, retried }: Details) {
    const c = useTheme()
    const [summary, set] = useState<Summary>(),
        [usage, meter] = useState<Usage>(),
        [tools, steps] = useState<Tool[]>()
    const [error, problem] = useState(''),
        [issues, report] = useState<string[]>([]),
        [busy, work] = useState(false),
        [rev, refresh] = useState(0)
    const [newRun, setNewRun] = useState<string>()
    const [confirmation, ask] = useState<'stop' | 'retry'>()
    const [stopRequested, markStopped] = useState(false)
    function reload() {
        refresh((v) => v + 1)
    }
    useEffect(() => {
        ask(undefined)
        markStopped(false)
        setNewRun(undefined)
    }, [id])
    useEffect(() => {
        let active = true
        problem('')
        report([])
        set(undefined)
        meter(undefined)
        steps(undefined)
        request<Summary>('run', { run: id })
            .then(async (value) => {
                if (!active) return
                set(value)
                const [cost, activity] = await Promise.allSettled([
                    request<Usage>('usage', { run: id }),
                    request<Tool[]>('activity', { thread: value.threadId, run: value.rootRunId }),
                ])
                if (!active) return
                const errors: string[] = []
                if (cost.status === 'fulfilled') meter(cost.value)
                else errors.push('Usage: ' + failure(cost.reason))
                if (activity.status === 'fulfilled') steps(activity.value)
                else errors.push('Tools: ' + failure(activity.reason))
                report(errors)
            })
            .catch((e) => {
                if (active) problem(failure(e))
            })
        return () => {
            active = false
        }
    }, [request, id, rev])
    async function open(retry = false) {
        if (!summary || busy) return
        work(true)
        problem('')
        try {
            if (retry) {
                const result = await request<Summary>('retryRun', { run: id })
                setNewRun(result.id)
                if (retried) {
                    retried(result.id)
                    return
                }
            }
            if (show) show(await request<Thread>('thread', { thread: summary.threadId }))
        } catch (e) {
            problem(failure(e))
        } finally {
            work(false)
        }
    }
    async function stop() {
        if (!summary || busy) return
        work(true)
        problem('')
        try {
            const result = await request<{ status: string }>('stop', { run: id })
            markStopped(runActive(result.status))
            reload()
        } catch (e) {
            problem(failure(e))
        } finally {
            work(false)
        }
    }
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button title="Back from run" icon="‹" press={close} disabled={busy} />
                <View style={s.fill}>
                    <T kind="name">Run details</T>
                </View>
                <Button title="Refresh run" icon="↻" press={reload} disabled={busy} />
            </View>
            {confirmation && (
                <Confirmation
                    title={confirmation === 'stop' ? 'Stop this run?' : 'Retry this run?'}
                    summary={
                        confirmation === 'stop'
                            ? 'The bot stops after its current step. Work already done stays in the run activity.'
                            : 'This sends the original message to the bot again and may incur usage charges.'
                    }
                    action={confirmation === 'stop' ? 'Confirm stop' : 'Confirm retry'}
                    danger={confirmation === 'stop'}
                    busy={busy}
                    cancel={() => ask(undefined)}
                    confirm={() => {
                        ask(undefined)
                        if (confirmation === 'stop') void stop()
                        else void open(true)
                    }}
                />
            )}
            {!!error && <Problem text={error} retry={summary ? undefined : reload} />}
            {((!error && !summary) || busy) && <Progress>{busy ? 'Waiting for the server…' : 'Loading run…'}</Progress>}
            {summary && (
                <FlatList
                    data={tools ?? []}
                    keyExtractor={(tool) => tool.toolCallId}
                    renderItem={({ item }) => <Step tool={item} />}
                    contentContainerStyle={s.page}
                    ListHeaderComponent={
                        <View style={s.group}>
                            <T kind="title" color={summary.status === 'failed' ? c.error : c.ink}>
                                {runStatusName(summary.status, summary.statusReason)}
                            </T>
                            {!!summary.startedAt && <TimestampLabel prefix="Started " at={summary.startedAt} />}
                            {!!summary.finishedAt && <TimestampLabel prefix="Ended " at={summary.finishedAt} />}
                            {summary.attempt > 1 && <T>Attempt {summary.attempt}</T>}
                            {(summary.error?.message || runReasonText(summary.statusReason)) && (
                                <T select>
                                    {summary.error?.message || runReasonText(summary.statusReason)}
                                </T>
                            )}
                            {stopRequested && runActive(summary.status) && (
                                <T kind="sub">
                                    Stop requested. The run ends after its current step. Work already
                                    done is kept below.
                                </T>
                            )}
                            <View style={controls}>
                                {show && (
                                    <Button
                                        title="Open chat"
                                        primary
                                        disabled={busy}
                                        press={() => open()}
                                    />
                                )}
                                {runActive(summary.status) && !stopRequested && (
                                    <Button
                                        title="Stop run"
                                        disabled={busy}
                                        press={() => ask('stop')}
                                        style={{ backgroundColor: c.panel }}
                                    >
                                        <T kind="name" color={c.error}>
                                            Stop run
                                        </T>
                                    </Button>
                                )}
                                {summary.status === 'failed' && !newRun && (
                                    <Button title="Retry run" disabled={busy} press={() => ask('retry')} />
                                )}
                            </View>
                            {!!newRun && <T>The retry started. Open the chat to follow it.</T>}
                            {issues.map((v) => (
                                <Problem text={v} key={v} />
                            ))}
                            {usage && (
                                <>
                                    <Numbers
                                        data={usage.own}
                                        currency={usage.currency}
                                        title="Tokens for this run"
                                    />
                                    {usage.modelOutputRate != null && (
                                        <T kind="sub">
                                            {usage.modelOutputRate.toFixed(1)} output tokens per second
                                        </T>
                                    )}
                                    {!!usage.tree && (
                                        <Numbers
                                            data={usage.tree}
                                            currency={usage.currency}
                                            title="Including delegated work"
                                        />
                                    )}
                                </>
                            )}
                            {tools?.length ? (
                                <T kind="name">Tool activity</T>
                            ) : tools ? (
                                <T kind="sub">No tool activity recorded.</T>
                            ) : (
                                !issues.length && <Progress>Loading activity…</Progress>
                            )}
                        </View>
                    }
                />
            )}
        </View>
    )
}

function Entry({
    bot,
    name,
    stamp,
    status,
    detail,
    press,
}: {
    bot?: Bot
    name: string
    stamp?: string
    status: string
    detail: string
    press: () => void
}) {
    const c = useTheme()
    const label = statusName(status)
    const when = useTimestamp(stamp)
    return (
        <Button
            title={[name, label, when, detail].filter(Boolean).join(', ')}
            press={press}
            style={[s.item, { paddingHorizontal: 2 }]}
        >
            <Face
                bot={bot}
                size={44}
                pose={status === 'failed' ? 'Failed' : status === 'needs you' ? 'Waiting' : 'Rest'}
            />
            <View style={[s.fill, { gap: 3 }]}>
                <View style={s.row}>
                    <View style={s.fill}>
                        <T one kind="name">
                            {name}
                        </T>
                    </View>
                    <T kind="sub" color={status === 'failed' ? c.error : c.live}>
                        {label}
                    </T>
                </View>
                <T one kind="sub">
                    {detail}
                </T>
                {!!stamp && <T kind="sub">{when}</T>}
            </View>
        </Button>
    )
}
function Decision({
    inChat,
    role,
    call,
    request,
    show,
    close,
    settled,
}: {
    inChat: boolean
    role: string
    call: Call
    request: Request
    show: (t: Thread) => void
    close: () => void
    settled: () => void
}) {
    const c = useTheme(),
        [busy, work] = useState(false),
        [error, problem] = useState('')
    const held = useWheelHeld()
    async function decide(approve?: boolean) {
        if (busy) return
        work(true)
        problem('')
        try {
            if (approve == null) show(await request<Thread>('thread', { thread: call.threadId }))
            else if (call.kind === 'approval') {
                await request('answer', { run: call.runId, call: call.id, approve })
                settled()
            }
        } catch (e) {
            problem(failure(e))
            work(false)
        }
    }
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button title="Back to waiting" icon="‹" disabled={busy} press={close} />
                <View style={s.fill}>
                    <T kind="name" one>
                        {call.botName}
                    </T>
                </View>
            </View>
            <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled" scrollEnabled={!held}>
                <T kind="name">{call.toolTitle || statusName(call.kind)}</T>
                {!!call.since && <TimestampLabel prefix="Waiting since " at={call.since} />}
                {requestsInput(call.toolName) ? (
                    <T>Open the chat to review this private request. Approval opens a separate form.</T>
                ) : inChat ? (
                    <T>Review the note and decide in your chat.</T>
                ) : proposesSkill(call.toolName) ? (
                    <SkillProposal call={call.id} bot={call.botName} waiting request={request} />
                ) : call.kind === 'approval' ? (
                    <ApprovalDetails key={call.id} tool={call.toolName} raw={call.arguments} />
                ) : (
                    <T kind="mono" one>{call.toolName}</T>
                )}
                {error && <Problem text={error} />}
                {call.kind === 'secret' ? (
                    <SecretRequest {...{ call, request, settled }} />
                ) : call.kind === 'takeover' && isSandboxHandover(call.toolName) ? (
                    <ScreenRequest {...{ role, call, request, settled }} />
                ) : call.kind === 'takeover' ? (
                    <T>
                        This request is not a sandbox screen handover. Answer it where the bot asked.
                    </T>
                ) : inChat || requestsInput(call.toolName) || proposesSkill(call.toolName) ? null : call.kind === 'approval' ? (
                    <View style={controls}>
                        <Button title="Deny" disabled={busy} press={() => decide(false)} />
                        <Button
                            primary
                            title="Approve once"
                            disabled={busy}
                            press={() => decide(true)}
                        />
                    </View>
                ) : (
                    <T>
                        This request requires a supported client. You can review the conversation here.
                    </T>
                )}
                <Button title="Open chat" disabled={busy} press={() => decide()} />
            </ScrollView>
        </View>
    )
}
