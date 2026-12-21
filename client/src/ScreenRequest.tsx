import React, { useLayoutEffect, useRef, useState } from 'react'
import { AppState, View } from 'react-native'
import type { Request } from './client'
import type { WaitingCallView } from './runDetail'
import {
    canUseScreen,
    screenUnavailable,
    type ScreenFrame,
    type ScreenInput,
    type ScreenStatus,
} from './screenAccess'
import { MaskedEntry, ScreenTarget } from './ScreenTarget'
import { Button, Input, Problem, T, s } from './ui'

function reasonOf(args: string) {
    try {
        const reason = JSON.parse(args)?.reason
        if (typeof reason === 'string') return reason.trim()
    } catch {
        // Older requests may have a plain description.
        return args
    }
}

export default function ScreenRequest({
    role,
    call,
    request,
    settled,
}: {
    role: string
    call: WaitingCallView
    request: Request
    settled: () => void
}) {
    const allowed = canUseScreen(role)
    const reason = reasonOf(call.arguments)
    const [status, setStatus] = useState<ScreenStatus>()
    const [opened, record] = useState(false)
    const [frame, show] = useState<ScreenFrame>()
    const [pending, progress] = useState('')
    const [error, report] = useState('')
    const [uncertain, stop] = useState(false)
    const [declining, explain] = useState(false)
    const [note, edit] = useState('')
    const busy = useRef(false)
    const visibility = useRef<'closed' | 'visible' | 'hidden'>('closed')
    const bot = call.botId

    useLayoutEffect(() => {
        visibility.current = AppState.currentState === 'background' ? 'hidden' : 'visible'
        const listener = AppState.addEventListener('change', (state) => {
            visibility.current = state === 'active' ? 'visible' : 'hidden'
            if (visibility.current !== 'visible') {
                clear()
                setStatus(undefined)
            }
        })
        if (allowed && visibility.current === 'visible') check()
        return () => {
            visibility.current = 'closed'
            listener.remove()
        }
    }, [])

    function clear() {
        show(undefined)
        edit('')
        explain(false)
    }
    function start(message: string) {
        if (busy.current || visibility.current !== 'visible') return false
        busy.current = true
        clear()
        report('')
        progress(message)
        return true
    }
    function end() {
        busy.current = false
        progress('')
    }
    async function check() {
        if (!allowed || !start('Checking the sandbox…')) return
        setStatus(undefined)
        try {
            setStatus(await request<ScreenStatus>('screenStatus', { bot }))
        } catch {
            report('Couldn’t check screen access. Check the sandbox again or answer below.')
        } finally {
            end()
        }
    }
    function lost(message: string) {
        clear()
        setStatus(undefined)
        report(message)
    }
    // Only the open/resume action can request wake. After input, take one new
    // picture if the person is still looking. There is no background polling.
    async function picture(wake: boolean) {
        if (visibility.current !== 'visible') return
        progress(wake ? 'Resuming the sandbox…' : 'Getting the screen…')
        try {
            const next = await request<ScreenFrame>('screenFrame', { bot, wake })
            if (visibility.current === 'visible') {
                if (wake) setStatus((current) => current && { ...current, state: 'running' })
                show(next)
            }
        } catch {
            lost('Couldn’t get the screen. Check the sandbox before trying again.')
        }
    }
    async function open() {
        if (!allowed || !status || screenUnavailable(status)) return
        if (!start(opened ? 'Getting the screen…' : 'Recording takeover…')) return
        try {
            if (!opened) {
                await request('takeOver', { call: call.id })
                record(true)
            }
            await picture(!frame && status.state === 'paused')
        } catch {
            stop(true)
            report(
                'Couldn’t confirm the takeover. Go back to check whether the request is still waiting.',
            )
        } finally {
            end()
        }
    }
    async function input(action: ScreenInput) {
        if (!allowed || !frame || !start('Sending input…')) return
        try {
            await request('screenInput', { bot, view: frame.view, ...action })
            await picture(false)
        } catch {
            lost(
                'Couldn’t confirm that input. Check the sandbox and look at a new picture before sending anything else.',
            )
        } finally {
            end()
        }
    }
    async function handBack(done: boolean) {
        if (!start('Handing back the screen…')) return
        try {
            await request('handBack', { call: call.id, done, note: done ? undefined : note })
            if (visibility.current !== 'closed') settled()
        } catch {
            stop(true)
            report(
                'Couldn’t confirm the handback. Go back to check whether the request is still waiting.',
            )
        } finally {
            end()
        }
    }
    const unavailable = status && screenUnavailable(status)
    const paused = !frame && status?.state === 'paused'
    return (
        <View style={s.group}>
            {!!reason && <T>{reason}</T>}
            {!allowed && (
                <T>
                    Only space owners and admins can use the screen. You can still answer the request.
                </T>
            )}
            {allowed && !uncertain && (
                <T kind="sub">
                    Others may use this screen and existing processes can keep running. The bot may see
                    what’s on screen and use any signed-in session.
                </T>
            )}
            {!!error && <Problem text={error} />}
            {!!pending && (
                <View accessibilityLiveRegion="polite">
                    <T>{pending}</T>
                </View>
            )}
            {!pending && !uncertain && (
                <>
                    {!declining && allowed && (!status || unavailable) && (
                        <>
                            {!!unavailable && <T>{unavailable}</T>}
                            <Button title="Check sandbox" press={check} />
                        </>
                    )}
                    {!declining && allowed && status && !unavailable && (
                        <>
                            {status.botWorking && <T>The bot has an active run.</T>}
                            {paused && <T>The sandbox is paused. Opening the screen will resume it.</T>}
                            {frame && (
                                <ScreenControls
                                    frame={frame}
                                    input={input}
                                    failed={() =>
                                        lost('Couldn’t display the picture. Check the sandbox again.')
                                    }
                                />
                            )}
                            <Button
                                primary={!opened}
                                title={
                                    paused
                                        ? opened
                                            ? 'Resume sandbox'
                                            : 'Take over and resume'
                                        : opened
                                          ? 'Refresh screen'
                                          : 'Take over screen'
                                }
                                press={open}
                            />
                        </>
                    )}
                    {declining ? (
                        <>
                            <T>Tell the bot what you couldn’t do. Leave out passwords and codes.</T>
                            <Input
                                label="Optional note for the bot"
                                maxLength={1000}
                                value={note}
                                onChangeText={edit}
                            />
                            <Button title="Send and hand back" press={() => handBack(false)} />
                            <Button
                                title="Cancel"
                                press={() => {
                                    edit('')
                                    explain(false)
                                }}
                            />
                        </>
                    ) : (
                        <>
                            <Button
                                title="Hand back as done"
                                primary={opened}
                                press={() => handBack(true)}
                            />
                            <Button
                                title="I couldn’t do it"
                                press={() => {
                                    clear()
                                    explain(true)
                                }}
                            />
                        </>
                    )}
                </>
            )}
        </View>
    )
}

export function ScreenControls({
    frame,
    input,
    failed,
}: {
    frame: ScreenFrame
    input: (action: ScreenInput) => void
    failed: () => void
}) {
    return (
        <ScreenTarget picture={frame} failed={failed}>
            {(point) => (
                <>
                    <Button
                        title="Click selected point"
                        disabled={!point}
                        press={() => point && input({ kind: 'click', ...point })}
                    />
                    <T kind="sub">
                        Input can wake the sandbox. Check the focused field first. Text is masked here
                        but may be visible on the screen.
                    </T>
                    <MaskedEntry
                        label="Text for the sandbox"
                        title="Type text"
                        send={(text) => input({ kind: 'type', text })}
                    />
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        {['Enter', 'Tab', 'Backspace', 'Escape'].map((key) => (
                            <Button
                                key={key}
                                title={'Press ' + key}
                                press={() => input({ kind: 'key', keys: [key] })}
                            />
                        ))}
                        {['up', 'down'].map((direction) => (
                            <Button
                                key={direction}
                                title={'Scroll ' + direction}
                                press={() => input({ kind: 'scroll', direction })}
                            />
                        ))}
                    </View>
                </>
            )}
        </ScreenTarget>
    )
}
