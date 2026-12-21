import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Alert, AppState, View } from 'react-native'
import { failure, type Request } from './client'
import type { WaitingCallView } from './runDetail'
import {
    canUseScreen,
    holdWords,
    isSandboxHandover,
    screenLive,
    screenRefreshDelay,
    screenUnavailable,
    type ScreenFrame,
    type ScreenInput,
    type ScreenPoint,
    type ScreenStatus,
} from './screenAccess'
import { LiveSandboxScreen } from './LiveSandboxScreen'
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

function time(stamp: string) {
    return new Date(stamp).toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
    })
}

function runEnded(status: string) {
    return status === 'completed' || status === 'failed' || status === 'cancelled'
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
    const handover = isSandboxHandover(call.toolName)
    const reason = reasonOf(call.arguments)
    const [shown, visible] = useState(AppState.currentState !== 'background')
    const [status, setStatus] = useState<ScreenStatus>()
    const [opened, record] = useState(false)
    const [frame, show] = useState<ScreenFrame>()
    const [control, take] = useState(false)
    const [pending, progress] = useState('')
    const [error, report] = useState('')
    const [pictureError, setPictureError] = useState('')
    const [uncertain, stop] = useState(false)
    const [declining, explain] = useState(false)
    const [note, edit] = useState('')
    const [stopping, stopRun] = useState(false)
    const [tick, retick] = useState(0)
    const busy = useRef(false)
    const failures = useRef(0)
    const refreshSoon = useRef(false)
    const visibility = useRef<'closed' | 'visible' | 'hidden'>('closed')
    const bot = call.botId
    const [snapshots, setSnapshots] = useState(false)
    const [takeOnOpen, setTakeOnOpen] = useState(false)
    const streaming = opened && !snapshots && !declining && screenLive(allowed && !uncertain, shown, status)
    const live = screenLive(opened && snapshots && !declining && !uncertain, shown, status)

    useLayoutEffect(() => {
        visibility.current = AppState.currentState === 'background' ? 'hidden' : 'visible'
        visible(visibility.current === 'visible')
        const listener = AppState.addEventListener('change', (state) => {
            const next = state === 'active'
            visibility.current = next ? 'visible' : 'hidden'
            visible(next)
            if (!next) {
                setTakeOnOpen(false)
                clear()
                setStatus(undefined)
            } else if (allowed && handover && visibility.current === 'visible') {
                check()
            }
        })
        if (allowed && handover && visibility.current === 'visible') check()
        return () => {
            visibility.current = 'closed'
            listener.remove()
        }
    }, [])

    // While the person watches, keep one picture coming at a time. Stop when hidden or
    // paused, never wake a paused sandbox, and clear the picture and control on a failure.
    useEffect(() => {
        if (!live || !status) return
        let cancelled = false
        let timer: ReturnType<typeof setTimeout> | undefined
        async function refresh() {
            if (cancelled || visibility.current !== 'visible') return
            try {
                const next = await request<ScreenFrame>('screenFrame', { bot, wake: false })
                if (cancelled || visibility.current !== 'visible') return
                failures.current = 0
                show(next)
                setPictureError('')
                timer = setTimeout(refresh, screenRefreshDelay(control, 0))
            } catch {
                if (cancelled) return
                failures.current += 1
                show(undefined)
                take(false)
                setPictureError(
                    'Lost the picture of the screen. Check the sandbox before using it again.',
                )
                timer = setTimeout(refresh, screenRefreshDelay(control, failures.current))
            }
        }
        const first = refreshSoon.current ? 300 : screenRefreshDelay(control, failures.current)
        refreshSoon.current = false
        timer = setTimeout(refresh, first)
        return () => {
            cancelled = true
            if (timer) clearTimeout(timer)
        }
    }, [live, status, bot, request, control, tick])

    // A stop is a request: read the sandbox state again while the run holds it.
    useEffect(() => {
        if (!stopping || !status?.hold || !shown) return
        let cancelled = false
        const runId = status.hold.run
        const timer = setTimeout(async () => {
            if (cancelled || visibility.current !== 'visible') return
            try {
                const next = await request<ScreenStatus>('screenStatus', { bot })
                if (cancelled || visibility.current !== 'visible') return
                setStatus(next)
                if (!next.hold || next.hold.run !== runId) stopRun(false)
            } catch {
                if (!cancelled) stopRun(false)
            }
        }, 5000)
        return () => {
            cancelled = true
            clearTimeout(timer)
        }
    }, [stopping, status, shown, bot, request])

    function clear() {
        show(undefined)
        edit('')
        explain(false)
        take(false)
        setPictureError('')
    }
    function start(message: string) {
        if (busy.current || visibility.current !== 'visible') return false
        setTakeOnOpen(false)
        busy.current = true
        report('')
        progress(message)
        return true
    }
    function end() {
        busy.current = false
        progress('')
    }
    async function check() {
        if (!allowed || !handover || !start('Checking the sandbox…')) return
        setStatus(undefined)
        clear()
        try {
            const next = await request<ScreenStatus>('screenStatus', { bot })
            if (visibility.current === 'visible') setStatus(next)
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
    // Only the open/resume action can request wake. After input, the live loop takes one
    // new picture soon if the person is still looking.
    async function picture(wake: boolean): Promise<boolean> {
        if (visibility.current !== 'visible') return false
        progress(wake ? 'Resuming the sandbox…' : 'Getting the screen…')
        try {
            const next = await request<ScreenFrame>('screenFrame', { bot, wake })
            if (visibility.current === 'visible') {
                if (wake) setStatus((current) => current && { ...current, state: 'running' })
                show(next)
                setPictureError('')
                return true
            }
        } catch {
            lost('Couldn’t get the screen. Check the sandbox before trying again.')
        }
        return false
    }
    async function open() {
        if (!allowed || !handover || !status || screenUnavailable(status)) return
        const already = opened
        if (!start(already ? 'Getting the screen…' : 'Recording takeover…')) return
        try {
            if (!already) {
                await request('takeOver', { call: call.id })
                record(true)
            }
            if (visibility.current !== 'visible') return
            if (status.screenStream !== false && !snapshots && (status.state === 'running' || status.screenStream)) {
                setTakeOnOpen(!already)
                if (status.state === 'paused') {
                    await picture(true)
                    show(undefined)
                }
                return
            }
            setSnapshots(true)
            const ok = await picture(status.state === 'paused')
            if (ok && !already && visibility.current === 'visible') take(true)
        } catch {
            stop(true)
            report(
                'Couldn’t confirm the takeover. Go back to check whether the request is still waiting.',
            )
        } finally {
            end()
        }
    }
    function fallback() {
        setSnapshots(true)
        if (!start('Getting a snapshot…')) return
        void picture(false).finally(end)
    }
    function answer(done: boolean) {
        setTakeOnOpen(false)
        if (done) void handBack(true)
        else {
            clear()
            explain(true)
        }
    }
    async function input(action: ScreenInput) {
        if (!allowed || !handover || !control || !frame || !start('Sending input…')) return
        try {
            await request('screenInput', { bot, view: frame.view, ...action })
            refreshSoon.current = true
            failures.current = 0
            retick((value) => value + 1)
        } catch {
            lost(
                'Couldn’t confirm that input. Check the sandbox and look at a new picture before sending anything else.',
            )
        } finally {
            end()
        }
    }
    async function handBack(done: boolean) {
        const said = done ? undefined : note
        if (!start('Handing back the screen…')) return
        clear()
        stop(true)
        try {
            await request('handBack', { call: call.id, done, note: said })
            if (visibility.current !== 'closed') settled()
        } catch {
            report(
                'Couldn’t confirm the handback. Go back to check whether the request is still waiting.',
            )
        } finally {
            end()
        }
    }
    async function stopHeldRun() {
        const hold = status?.hold
        if (!allowed || !hold || stopping || !start('Stopping the run…')) return
        try {
            const result = await request<{ status: string }>('stop', { run: hold.run })
            if (visibility.current !== 'visible') return
            if (runEnded(result.status)) settled()
            else stopRun(true)
        } catch (e) {
            report(failure(e))
        } finally {
            end()
        }
    }
    function confirmStop() {
        const hold = status?.hold
        if (!hold) return
        Alert.alert(
            'Stop the run that holds this screen?',
            'This ends the bot’s run. Work already done is kept in its activity.',
            [
                { text: 'Cancel', style: 'cancel' },
                { text: 'Stop run', style: 'destructive', onPress: () => void stopHeldRun() },
            ],
        )
    }
    if (!handover) {
        return (
            <View style={s.group}>
                <T>
                    This request is not a sandbox screen handover. Answer it where the bot asked.
                </T>
            </View>
        )
    }
    const unavailable = status && screenUnavailable(status)
    const paused = !frame && status?.state === 'paused'
    const hold = status?.hold && !declining ? status.hold : undefined
    return (
        <View style={s.group}>
            {!!reason && <T>{reason}</T>}
            {!allowed && (
                <T>
                    Only space owners and admins can use the screen. You can still answer the request.
                </T>
            )}
            {allowed && !uncertain && !streaming && (
                <T kind="sub">
                    Others may use this screen and existing processes can keep running. The bot may see
                    what’s on screen and use any signed-in session.
                </T>
            )}
            {!!(error || pictureError) && <Problem text={error || pictureError} />}
            {!!pending && (
                <View accessibilityLiveRegion="polite">
                    <T>{pending}</T>
                </View>
            )}
            {!pending && !uncertain && (
                <>
                    {!!hold && (
                        <View style={s.group}>
                            <T>{holdWords(hold)}</T>
                            {!!hold.since && <T kind="sub">Waiting since {time(hold.since)}.</T>}
                            {stopping ? (
                                <T kind="sub">Stopping the run. The screen frees once it stops.</T>
                            ) : (
                                allowed && (
                                    <Button title="Stop the run that holds it" press={confirmStop} />
                                )
                            )}
                        </View>
                    )}
                    {!declining && allowed && (!status || unavailable) && (
                        <>
                            {!!unavailable && <T>{unavailable}</T>}
                            <Button title="Check sandbox" press={check} />
                        </>
                    )}
                    {streaming && <LiveSandboxScreen {...{ request, bot, answer, fallback, takeOnOpen }}
                        name={call.botName} working={!!status?.botWorking} />}
                    {!streaming && !declining && allowed && status && !unavailable && (
                        <>
                            {status.botWorking && <T>The bot has an active run.</T>}
                            {paused && <T>The sandbox is paused. Opening the screen will resume it.</T>}
                            {snapshots && <T>Live screen unavailable. Snapshot input isn’t exclusive.</T>}
                            {frame && (
                                <>
                                    {opened && !control && (
                                        <T kind="sub">
                                            Viewing the screen. Take control to click, type or press keys.
                                        </T>
                                    )}
                                    <ScreenTarget
                                        picture={frame}
                                        interactive={control}
                                        failed={() =>
                                            lost('Couldn’t display the picture. Check the sandbox again.')
                                        }
                                    >
                                        {(point) =>
                                            control ? (
                                                <ScreenControls point={point} input={input} />
                                            ) : null
                                        }
                                    </ScreenTarget>
                                </>
                            )}
                            {!opened && (
                                <Button
                                    primary
                                    title={paused ? 'Take over and resume' : 'Take over screen'}
                                    press={open}
                                />
                            )}
                            {opened && (
                                <>
                                    <Button title="Refresh screen" press={open} />
                                    <Button
                                        title={control ? 'Release control' : 'Take control'}
                                        disabled={!control && !frame}
                                        press={() => take(!control)}
                                    />
                                </>
                            )}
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
                    ) : !streaming && (
                        <>
                            <Button
                                title="Hand back as done"
                                primary={opened}
                                press={() => handBack(true)}
                            />
                            <Button
                                title="I couldn’t do it"
                                press={() => answer(false)}
                            />
                        </>
                    )}
                </>
            )}
        </View>
    )
}

export function ScreenControls({
    point,
    input,
}: {
    point?: ScreenPoint
    input: (action: ScreenInput) => void
}) {
    return (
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
    )
}
