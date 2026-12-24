import { useTheme } from './theme'
import React, { useEffect, useRef, useState } from 'react'
import { ScrollView } from 'react-native'
import { openExternal } from './bridge'
import type { Connection, Request } from './client'
import type { SignInStart } from './providerOptions'
import { Button, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    kind: string
    name: string
    saved: (connection: Connection) => void
    cancel: () => void
}

export default function ModelSignIn({ request, kind, name, saved, cancel }: Props) {
    const c = useTheme()
    const [attempt, show] = useState<SignInStart>()
    const [answer, enter] = useState('')
    const [problem, report] = useState('')
    const [busy, work] = useState(false)
    const active = useRef(true)
    const pending = useRef(false)
    const checking = useRef(false)
    const current = useRef<SignInStart | undefined>(undefined)
    useEffect(() => {
        active.current = true
        return () => {
            active.current = false
            if (current.current?.wait === 'poll') {
                void request('cancelModelSignIn', { attemptId: current.current.attemptId }).catch(() => {})
            }
        }
    }, [request])

    async function act(action: 'start' | 'finish' | 'cancel' | 'check') {
        const reading = action === 'check'
        if (pending.current || (reading && checking.current)) return
        if (reading) checking.current = true
        else {
            pending.current = true
            work(true)
        }
        report('')
        const attemptId = current.current?.attemptId
        try {
            if (action === 'start') {
                const started = await request<SignInStart>('startModelSignIn', { kind })
                if (!active.current) {
                    if (started.wait === 'poll') await request('cancelModelSignIn', { attemptId: started.attemptId })
                    return
                }
                current.current = started
                show(started)
                return
            }
            if (action === 'cancel') {
                if (current.current?.wait === 'poll') await request('cancelModelSignIn', { attemptId })
                current.current = undefined
                if (active.current) cancel()
                return
            }
            let connection: Connection | null
            if (action === 'finish') {
                enter('')
                connection = await request<Connection>('finishModelSignIn', { attemptId, query: answer })
            } else {
                const result = await request<{ status: string; connection: Connection | null }>('readModelSignIn', { attemptId })
                if (pending.current || current.current?.attemptId !== attemptId || result.status === 'waiting' || !active.current) return
                connection = result.connection
            }
            current.current = undefined
            if (active.current && connection) saved(connection)
            else if (active.current) {
                show(undefined)
                enter('')
                report('Sign-in expired or was declined. Start again when you’re ready.')
            }
        } catch (error) {
            if (!active.current || (reading && (pending.current || current.current?.attemptId !== attemptId))) return
            if (action === 'cancel') {
                current.current = undefined
                show(undefined)
                enter('')
                report('Couldn’t confirm cancellation. Close this screen and check your connections.')
            } else if (action === 'start') {
                report(error instanceof Error && 'status' in error && error.status === 403
                    ? 'This server does not allow that sign-in.' : 'Couldn’t start sign-in. Check the provider setup and try again.')
            } else report('Couldn’t confirm sign-in. Check the status or cancel and start again.')
        } finally {
            if (reading) checking.current = false
            else {
                pending.current = false
                if (active.current) work(false)
            }
        }
    }

    useEffect(() => {
        if (!attempt || attempt.wait === 'paste' || problem || busy) return
        const timer = setInterval(() => void act('check'), 5000)
        return () => clearInterval(timer)
    }, [attempt, problem, busy, request])

    const label = attempt?.wait === 'paste' ? 'Sign-in code' : 'Return address'
    return (
        <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
            <T kind="title">Sign in to {name}</T>
            <T>Your sign-in is personal. Other people in this space use their own accounts.</T>
            {!attempt ? (
                <Button primary title={busy ? 'Starting…' : 'Start sign-in'} disabled={busy} press={() => act('start')} />
            ) : (
                <>
                    {attempt.wait === 'return' && <T kind="sub">Closing this screen stops checking. A pending browser approval can still finish.</T>}
                    {!!attempt.code && <T kind="mono" select>{attempt.code}</T>}
                    <T>{attempt.wait === 'poll'
                        ? 'Enter this code on the provider’s page. Return here after approval.'
                        : attempt.wait === 'paste' ? 'Copy the code from the provider and paste it here.'
                        : 'Return here after approval. If the final page doesn’t open, paste its full address below.'}</T>
                    <Button title="Open provider" primary={!answer} disabled={busy}
                        press={() => openExternal(attempt.address).catch(() => report('Couldn’t open the provider.'))} />
                    {attempt.wait !== 'poll' && (
                        <>
                            <T>{label}</T>
                            <Input label={label} value={answer} onChangeText={enter} secureTextEntry editable={!busy}
                                autoCorrect={false} autoCapitalize="none" autoComplete="off" importantForAutofill="no" />
                            <Button title="Finish sign-in" primary={!!answer} disabled={busy || !answer.trim()}
                                press={() => act('finish')} />
                        </>
                    )}
                    {attempt.wait !== 'paste' && !problem && <T kind="sub">Waiting for approval…</T>}
                    {!!problem && <Button title="Check status" disabled={busy} press={() => act('check')} />}
                </>
            )}
            {!!problem && <Problem text={problem} />}
            <Button title={!attempt ? 'Cancel' : attempt.wait === 'poll' ? 'Cancel sign-in' : 'Close'} press={() => act('cancel')} disabled={busy} />
        </ScrollView>
    )
}
