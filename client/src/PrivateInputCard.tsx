import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AppState, Keyboard, Platform, type TextInput, View } from 'react-native'
import { ChatCardSurface } from './AgentCard'
import { label, type Request, type Thread } from './client'
import { protectPrivatePreview } from './privatePreview'
import { ApiError } from './http'
import {
    currentPrivateInput, inputProblem, openInput, outcomes, type PrivateCard, type PrivateValues, type Receipt,
} from './privateInput'
import { cardLayout, useTheme } from './theme'
import { Button, Input, s, T, Toggle } from './ui'

type Props = {
    request: Request
    thread: Thread
    name: string
    run?: string
    call?: string
    waiting: boolean
    suspended: boolean
    change: object
    onWaiting: (waiting: boolean) => void
}
type Write = 'submitPrivateInput' | 'revokePrivateInput' | 'declinePrivateInput'
type Submission = PrivateValues & { ttlMinutes: number; shareAnswer?: true }
const wrap = [s.row, { flexWrap: 'wrap' as const }]
const checkAgain = 'Couldn’t confirm the request. Check its status before continuing.'

export default function PrivateInputCard({ request, thread, name, run, call, waiting, suspended, change, onWaiting }: Props) {
    const c = useTheme()
    const [card, show] = useState<PrivateCard>()
    const [problem, report] = useState('')
    const [busy, setBusy] = useState(false)
    const [checking, setChecking] = useState(false)
    const [dismissed, dismiss] = useState(false)
    const [hidden, hide] = useState(AppState.currentState !== 'active')
    const [refresh, retry] = useState(0)
    const [notice, inform] = useState<{ requestId: string; message: string }>()
    const [failedRevoke, setFailedRevoke] = useState<string>()
    const writing = useRef(false)
    const revision = useRef(0)
    const target = useRef<{ run: string; call: string; hint?: string } | undefined>(undefined)
    const active = !suspended && !hidden
    const threadId = thread.id
    const botId = thread.botId

    useLayoutEffect(() => {
        const subscription = AppState.addEventListener('change', next => hide(next !== 'active'))
        const page = globalThis as {
            addEventListener?: (type: string, handle: () => void) => void
            removeEventListener?: (type: string, handle: () => void) => void
        }
        const leave = () => hide(true)
        const resume = () => hide(AppState.currentState !== 'active')
        if (Platform.OS === 'web') {
            page.addEventListener?.('pagehide', leave)
            page.addEventListener?.('pageshow', resume)
        }
        return () => {
            subscription.remove()
            page.removeEventListener?.('pagehide', leave)
            page.removeEventListener?.('pageshow', resume)
        }
    }, [])

    useLayoutEffect(() => {
        const current = ++revision.current
        setChecking(false)
        // Keep a recovered request while the event stream still points at its predecessor.
        const previous = target.current
        if (run && (previous?.run !== run || (call && previous.call !== call && previous.hint !== call))) {
            target.current = undefined
            show(undefined)
            dismiss(false)
            report('')
        }
        if (!active) {
            show(undefined)
            return
        }
        // A signal can race the POST. Its completion always schedules a fresh status read.
        if (writing.current) return
        const known = target.current?.call ?? call
        const runId = run ?? target.current?.run
        if (!runId || (!known && !waiting)) return
        if (known) setChecking(true)
        const isCurrent = () => current === revision.current
        void currentPrivateInput(request, threadId, botId, runId, known, waiting, isCurrent).then(next => {
            if (!isCurrent()) return
            if (next?.requestId !== known) dismiss(false)
            target.current = next && { run: next.runId, call: next.requestId, hint: call }
            report('')
            show(next)
        }).catch(error => {
            if (current !== revision.current) return
            show(undefined)
            if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
                target.current = undefined
                report('')
            } else report(checkAgain)
        }).finally(() => {
            if (current === revision.current) setChecking(false)
        })
        return () => { ++revision.current }
    }, [active, run, call, waiting, change, refresh, request, threadId, botId])

    const expires = card?.expiresAt
    useEffect(() => {
        if (!expires || !card || !openInput(card.status) || Date.parse(expires) <= Date.now()) return
        const timer = setTimeout(() => {
            show(value => value?.expiresAt === expires ? { ...value, status: 'expired', expiresAt: null } : value)
            retry(n => n + 1)
        }, Math.max(0, Date.parse(expires) - Date.now()))
        return () => clearTimeout(timer)
    }, [expires, card?.status])

    useLayoutEffect(() => {
        if (card && openInput(card.status)) return protectPrivatePreview()
    }, [card?.status])

    function respond(action: Write, values?: Submission) {
        if (!active || !card || !run || writing.current || card.runId !== run) return
        if (!card.expiresAt || Date.parse(card.expiresAt) <= Date.now()) {
            show(undefined)
            retry(n => n + 1)
            return
        }
        const current = ++revision.current
        writing.current = true
        setBusy(true)
        show(undefined)
        inform(undefined)
        setFailedRevoke(undefined)
        Keyboard.dismiss()
        request<Receipt>(action, {
            thread: threadId, call: card.requestId,
            ...(values && { ...values, confirmation: card.confirmation }),
        }).then(result => {
            if (current === revision.current) show({ ...card, ...result, answer: false, token: false })
        }, error => {
            if (action === 'revokePrivateInput') {
                setFailedRevoke(card.requestId)
                return
            }
            // A thread signal can invalidate the read revision while this write is pending.
            const message = action === 'declinePrivateInput'
                ? 'Couldn’t decline this request. Try again if still pending.'
                : error instanceof ApiError && [400, 413].includes(error.status)
                    ? 'Input refused. Check the fields and enter fresh values.'
                    : 'The change was not confirmed. If still pending, enter fresh values.'
            inform({ requestId: card.requestId, message })
        }).finally(() => {
            writing.current = false
            setBusy(false)
            retry(n => n + 1)
        })
    }

    const visible = active && (!card || !run || card.runId === run) && !!(card || problem || busy || checking)
    const awaitingInput = visible && (card ? openInput(card.status) : waiting || busy || checking)
    useLayoutEffect(() => {
        onWaiting(awaitingInput)
        return () => onWaiting(false)
    }, [awaitingInput, onWaiting])
    if (!visible) return null
    const pending = card?.status === 'pending'
    const expired = !!expires && Date.parse(expires) <= Date.now()
    return (
        <ChatCardSurface>
            <View testID="private-input" collapsable={false} style={s.group}>
                <T kind="name">Private request from {name}</T>
                <T kind="sub">{label(thread)}</T>
                <View accessibilityLiveRegion="polite">
                    <T>{busy ? 'Updating private request…' : problem || (!card ? 'Checking request…' :
                        expired ? outcomes.expired : outcomes[card.status])}</T>
                </View>
                {!!problem && <Button title="Check status" press={() => retry(n => n + 1)} />}
                {card && expires && !busy && !expired && openInput(card.status) && !!run && (
                    <>
                        <T kind="sub">{pending ? 'Respond by ' : 'Expires by '}{new Date(expires).toLocaleString()}</T>
                        {pending && dismissed ? (
                            <Button title="Review private request" press={() => dismiss(false)} />
                        ) : pending ? (
                            <PrivateForm key={card.confirmation} card={card} respond={respond}
                                notice={notice?.requestId === card.requestId ? notice.message : ''}
                                close={() => dismiss(true)} />
                        ) : card.status === 'submitted' ? (
                            <>
                                {failedRevoke === card.requestId && <View accessibilityRole="alert">
                                    <T color={c.error}>Couldn’t revoke this input. Try again before the action starts.</T>
                                </View>}
                                <Button title="Revoke" press={() => respond('revokePrivateInput')} />
                            </>
                        ) : null}
                    </>
                )}
            </View>
        </ChatCardSurface>
    )
}

const fieldProps = {
    autoComplete: 'off', textContentType: 'none', importantForAutofill: 'no',
    autoCorrect: false, autoCapitalize: 'none', spellCheck: false,
} as const

function PrivateForm({ card, notice, respond, close }: {
    card: PrivateCard
    notice: string
    respond: (action: Write, values?: Submission) => void
    close: () => void
}) {
    const c = useTheme()
    const fields = useRef<PrivateValues>({})
    const answer = useRef<React.ComponentRef<typeof TextInput>>(null)
    const token = useRef<React.ComponentRef<typeof TextInput>>(null)
    const [share, consent] = useState(false)
    const [ttlMinutes, choose] = useState(card.ttlMinutes[0])
    const [problem, report] = useState(notice)
    const divider = { borderTopWidth: cardLayout.line, borderColor: c.line, paddingTop: cardLayout.space }
    function clear() {
        fields.current = {}
        answer.current?.clear()
        token.current?.clear()
    }
    useLayoutEffect(() => {
        const subscription = AppState.addEventListener('change', next => { if (next !== 'active') clear() })
        return () => {
            subscription.remove()
            clear()
        }
    }, [])
    function submit() {
        const error = inputProblem(card, fields.current, share)
        if (error) return report(error)
        const values = { ...fields.current, ttlMinutes, ...(share && { shareAnswer: true as const }) }
        clear()
        respond('submitPrivateInput', values)
    }
    return (
        <>
            <View>
                <T kind="sub">Reason from the agent</T>
                <T>{card.reason}</T>
            </View>
            <View style={divider}>
                <T kind="sub">Verified action and destination</T>
                <T kind="name">{card.operation}</T>
                <T kind={card.token ? 'mono' : 'body'}>{card.destination}</T>
            </View>
            {card.answer && <View style={[s.group, divider]}>
                <T kind="name">Shared with the agent</T>
                <T kind="sub">Your answer can appear in chat history. Keep secrets out.</T>
                <Input {...fieldProps} ref={answer} label="Answer to share with the agent" placeholder="Answer"
                    onChangeText={text => { fields.current.answer = text }} />
                <Toggle label="Share my answer with the agent" value={share} change={consent} />
            </View>}
            {card.token && <View style={[s.group, divider]}>
                <T kind="name">Used only by this action</T>
                <T kind="sub">Limit the token to Actions read access for this repository. The first handoff consumes it, even if the action fails.</T>
                <Input {...fieldProps} ref={token} label="GitHub token for this action only" placeholder="GitHub token"
                    secureTextEntry onChangeText={text => { fields.current.githubToken = text }} />
            </View>}
            <View style={divider}>
                <T kind="name">Expire unused input after</T>
                <View style={wrap}>
                    {card.ttlMinutes.map(minutes => <Button key={minutes} active={minutes === ttlMinutes}
                        title={minutes + (minutes === 1 ? ' minute' : ' minutes')} label={minutes + ' min'}
                        press={() => choose(minutes)} />)}
                </View>
                <T kind="sub">Use starts immediately. You can revoke only before the action claims it.</T>
            </View>
            {!!problem && <View accessibilityRole="alert"><T color={c.error}>{problem}</T></View>}
            <View style={wrap}>
                <Button title="Send input" primary press={submit} />
                <Button title="Decline" press={() => { clear(); respond('declinePrivateInput') }} />
                <Button title="Dismiss" press={() => { clear(); close() }} />
            </View>
        </>
    )
}
