import React, { useLayoutEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import type { Request } from './client'
import type { ActivityToolView, WaitingCallView } from './runDetail'
import { MaskedEntry, ScreenTarget } from './ScreenTarget'
import type { ScreenPoint } from './screenAccess'
import { typingResult, type SecretCardView, WaitingResponseProblem } from './waitingResponses'
import { ApiError } from './http'
import { Button, Problem, s, T } from './ui'

type Phase =
    | 'loading'
    | 'review'
    | 'sending'
    | 'checking'
    | 'declining'
    | 'failed'
    | ReturnType<typeof typingResult>

export default function SecretRequest({
    call,
    request,
    settled,
}: {
    call: WaitingCallView
    request: Request
    settled: () => void
}) {
    const [phase, change] = useState<Phase>('loading')
    const [card, show] = useState<SecretCardView>()
    const [error, report] = useState('')
    const active = useRef(false)
    const busy = useRef(false)
    const target = { call: call.id, bot: call.botId }

    useLayoutEffect(() => {
        active.current = true
        load()
        return () => {
            active.current = false
        }
    }, [])

    function clear(next: Phase) {
        show(undefined)
        report('')
        change(next)
    }
    function failed(message: string) {
        clear('failed')
        report(message)
    }
    async function load() {
        if (busy.current) return
        busy.current = true
        clear('loading')
        try {
            const result = await request<SecretCardView>('secretCard', target)
            show(result)
            change('review')
        } catch {
            failed('Couldn’t load the secret request. Check that it’s still waiting.')
        } finally {
            busy.current = false
        }
    }
    async function check() {
        change('checking')
        try {
            const tools = await request<ActivityToolView[]>('activity', {
                // The helper's thread returns its own subtree, without the parent run.
                run: call.runId,
                thread: call.threadId,
            })
            change(typingResult(tools, call))
        } catch {
            change('unknown')
        }
    }
    async function send(value: string, point: ScreenPoint) {
        if (busy.current) return
        busy.current = true
        clear('sending')
        try {
            await request('sendSecret', { ...target, ...point, value })
            if (active.current) await check()
        } catch (error) {
            if (
                error instanceof WaitingResponseProblem ||
                (error instanceof ApiError && error.status >= 400 && error.status < 500)
            ) {
                failed(error.message)
            } else change('unknown')
        } finally {
            busy.current = false
        }
    }
    async function decline() {
        if (busy.current) return
        busy.current = true
        clear('declining')
        try {
            await request('answer', { call: call.id, approve: false })
            if (active.current) settled()
        } catch {
            failed('Couldn’t confirm the refusal. Check whether the request is still waiting.')
        } finally {
            busy.current = false
        }
    }
    return (
        <View style={s.group} accessibilityLiveRegion="polite">
            {phase === 'loading' && <T>Loading the secret request…</T>}
            {phase === 'declining' && <T>Declining the request…</T>}
            {phase === 'sending' && <T>Sending the value…</T>}
            {phase === 'checking' && <T>Checking whether the value was typed…</T>}
            {phase === 'typed' && <T>The sandbox confirmed it typed the value.</T>}
            {phase === 'unconfirmed' && (
                <Problem text="The sandbox couldn’t confirm typing. Check the run before trying again." />
            )}
            {phase === 'unknown' && (
                <>
                    <Problem text="It’s unclear whether the value was typed. Check the result before sending it again." />
                    <Button title="Check result" press={check} />
                </>
            )}
            {error && <Problem text={error} />}
            {card && (
                <>
                    <T kind="name">{card.label}</T>
                    <T>Window title set by the page</T>
                    <T>{card.windowTitle}</T>
                    {card.origin ? <T kind="mono">{card.origin}</T> : <T>Site address unavailable.</T>}
                    <T>
                        DroverHand hasn’t verified this site. Check the address and move the ring to the
                        intended field if needed.
                    </T>
                    <ScreenTarget
                        picture={card}
                        initial={card}
                        failed={() =>
                            failed(
                                'Couldn’t display the screen. Reload the request to check the field.',
                            )
                        }
                    >
                        {(point) =>
                            point && (
                                <MaskedEntry
                                    primary
                                    label="Secret value"
                                    title={card.submit ? 'Type and press Enter' : 'Type value'}
                                    send={(value) => send(value, point)}
                                />
                            )
                        }
                    </ScreenTarget>
                </>
            )}
            {(phase === 'review' || phase === 'failed') && (
                <>
                    <Button title="Reload request" press={load} />
                    <Button title="Decline request" press={decline} />
                </>
            )}
        </View>
    )
}
