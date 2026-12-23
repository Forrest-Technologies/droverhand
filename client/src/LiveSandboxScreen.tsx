import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Image, Platform, View, type GestureResponderEvent, type ViewStyle } from 'react-native'
import type { Request } from './client'
import { focusControl } from './Feedback'
import { SandboxKeyboard, type KeyboardRef } from './SandboxKeyboard'
import { screenKey } from './sandboxKeys'
import { leaveChord } from './screenKeys'
import { openScreen, screenQueue } from './sandboxSessions'
import { screenPoint, typedPieces, wheelLinesOf, type ScreenFrame, type ScreenInput, type ScreenPoint } from './screenAccess'
import { cardLayout, useTheme } from './theme'
import { Button, T, s } from './ui'
import { useSandboxSession } from './useSandboxSession'
import { holdWheel, watchWheel, type WheelTurn } from './wheel'

type Props = {
    request: Request
    bot: string
    name: string
    working: boolean
    fallback: () => void
    answer?: (done: boolean) => void
    takeOnOpen?: boolean
}

export function LiveSandboxScreen({ request, bot, name, working, fallback, answer, takeOnOpen }: Props) {
    const c = useTheme()
    const [frame, show] = useState<ScreenFrame>()
    const [ready, loaded] = useState(false)
    const [mode, change] = useState<'watch' | 'taking' | 'control' | 'releasing'>('watch')
    const [problem, report] = useState('')
    const queued = useRef<ReturnType<typeof screenQueue> | undefined>(undefined)
    const action = useRef<React.ComponentRef<typeof View>>(null)
    const field = useRef<KeyboardRef>(null)
    const autoTake = useRef(takeOnOpen)
    const { current, phase, fail, retry } = useSandboxSession(request, bot, openScreen, show, () => {
        queued.current?.cancel()
        queued.current = undefined
        autoTake.current = false
        show(undefined)
        loaded(false)
        change('watch')
        report('')
    })
    const input = mode === 'control'
    const watching = phase === 'open' && ready && mode === 'watch'
    useLayoutEffect(() => {
        if (watching && autoTake.current) {
            autoTake.current = false
            void take()
        } else if (watching) focusControl(action.current)
        if (phase === 'unavailable') fallback()
    }, [watching, phase])
    async function take() {
        const session = current.current
        if (!session || !watching || queued.current) return
        report('')
        change('taking')
        try {
            await session.takeControl()
            if (current.current !== session) return
            queued.current = screenQueue(session, fail)
            change('control')
        } catch {
            if (current.current !== session) return
            change('watch')
            report('Couldn’t take control. Check whether someone else has it and try again.')
        }
    }
    async function release(done?: boolean) {
        const queue = queued.current
        if (!queue) {
            if (done !== undefined && mode === 'watch') answer?.(done)
            return
        }
        report('')
        change('releasing')
        const session = current.current
        try {
            if (!await queue.release() || current.current !== session) return
            queued.current = undefined
            change('watch')
            if (queue.wasCut()) {
                report('You handed back before all of the text was typed.')
                // Half a text isn't done, so the person answers again.
                if (done) return
            }
            if (done !== undefined) answer?.(done)
        } catch {
            if (current.current === session) fail()
        }
    }
    function enter(...events: ScreenInput[]) {
        const taken = queued.current?.send(...events) ?? true
        report(taken ? '' : 'The text is still being typed. Wait a moment and try again.')
    }
    function send(event?: ScreenInput) {
        if (!event) return report('That key isn’t supported. Try another key.')
        enter(event)
    }
    function type(value: string) {
        const pieces = typedPieces(value)
        if (!pieces) return report('That text can’t be typed here. It’s over 4,000 characters or has unsupported ones.')
        enter(...pieces.map((text) => ({ kind: 'type' as const, text })))
    }
    const state = {
        connecting: 'Connecting to the screen…', reconnecting: 'The connection dropped. Reconnecting in view-only mode…',
        closed: 'The screen disconnected.', hidden: 'Disconnected while the app was hidden.',
        unavailable: 'Live screen unavailable.',
        failed: 'Connection ended. Input or handback may not have reached the sandbox. Check before trying again.',
        open: mode === 'taking' ? 'Requesting exclusive control…' : mode === 'releasing' ? 'Handing back control…'
            : input ? 'You have exclusive control. ' + leaveChord + ' hands back.'
            : ready ? 'View only. Take control to type or click.' : 'Waiting for the first picture…',
    }[phase]
    return (
        <View style={s.group}>
            <View accessibilityLiveRegion="polite">
                <T color={input ? c.intent : phase === 'failed' ? c.error : c.ink}>{state}</T>
                {!!problem && <T color={c.error}>{problem}</T>}
            </View>
            {working && <T>The bot has an active run.</T>}
            {phase === 'open' && <>
                <T kind="sub">Others may see what you enter. Existing programs can keep running.</T>
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    {watching && <Button ref={action} title="Take control" primary={!answer} press={take} />}
                    {input && <Button title={answer ? 'Return to view only' : 'Hand back'} press={() => release()} />}
                    {answer && (input || watching) && <>
                        <Button title="Hand back as done" primary press={() => release(true)} />
                        <Button title="I couldn’t do it" press={() => release(false)} />
                    </>}
                </View>
            </>}
            {input && <SandboxKeyboard field={field} label="Screen keyboard" send={key => send(screenKey(key))}
                text={type} leave={() => release()} />}
            {phase === 'open' && frame && <Picture {...{ frame, input, send, name, field }} ready={() => loaded(true)} failed={fail} />}
            {['closed', 'hidden', 'failed'].includes(phase) && <>
                <Button title="Reconnect" press={retry} />
                {answer && <Button title="I couldn’t do it" press={() => answer(false)} />}
            </>}
        </View>
    )
}

type Pointer = { setPointerCapture(id: number): void }
// React Native for Windows puts these on the native event only.
type WindowsPointer = {
    isPrimary: boolean; button: number; pointerType: string
    offsetX: number; offsetY: number; clientX: number; clientY: number
}
type Gesture = { point: ScreenPoint; button: string; time: number }
const longPress = 500

function Picture({ frame, input, send, ready, failed, name, field }: {
    frame: ScreenFrame; input: boolean; send: (event: ScreenInput) => void
    ready: () => void; failed: () => void; name: string
    field: React.RefObject<KeyboardRef | null>
}) {
    const size = useRef({ width: 0, height: 0 })
    const gesture = useRef<Gesture | undefined>(undefined)
    // Windows measures a drag from whatever view is under the mouse, so the picture keeps its own corner.
    const corner = useRef<{ x: number; y: number } | undefined>(undefined)
    useLayoutEffect(() => { gesture.current = corner.current = undefined }, [input])
    // Windows reports a wheel turn without its place, so the picture keeps where the mouse is.
    const over = useRef<ScreenPoint | undefined>(undefined)
    const area = useRef<React.ComponentRef<typeof View>>(null)
    const rest = useRef({ turn: 0, sideways: false })
    const turned = React.useEffectEvent(({ turn, sideways }: WheelTurn) => {
        if (!over.current) return
        const lines = wheelLinesOf(rest.current, turn, sideways)
        if (!lines) return
        send({ kind: 'scroll', ...over.current, amount: Math.min(20, Math.abs(lines)),
            direction: sideways ? lines < 0 ? 'left' : 'right' : lines < 0 ? 'down' : 'up' })
    })
    const [hovered, setHovered] = useState(false)
    function hover(at?: ScreenPoint) {
        over.current = at
        setHovered(!!at)
    }
    // A picture can start under control before Windows has made its view. The mouse only finds it after.
    useEffect(() => {
        if (!input || !hovered) return
        holdWheel(true)
        const stop = watchWheel(area.current, (wheel) => turned(wheel))
        return () => {
            stop()
            holdWheel(false)
        }
    }, [input, hovered])
    // Once control ends, the picture no longer hears the mouse leave.
    useEffect(() => input ? () => hover() : undefined, [input])
    const point = (x: number, y: number) => screenPoint(x, y, size.current.width, size.current.height)
    // The other buttons of a mouse have no name here, and do nothing.
    function start(at?: ScreenPoint, button?: string) {
        if (!at || !button) return
        gesture.current = { point: at, button, time: Date.now() }
    }
    function finish(at?: ScreenPoint, touch = false) {
        const from = gesture.current
        gesture.current = undefined
        if (!from || !at) return
        if (Math.hypot(from.point.x - at.x, from.point.y - at.y) > cardLayout.space) {
            send({ kind: 'drag', ...from.point, x2: at.x, y2: at.y, button: from.button })
        } else {
            const button = touch && Date.now() - from.time >= longPress ? 'right' : from.button
            send({ kind: 'click', ...at, button })
        }
        if (!touch) field.current?.focus()
    }
    function webPoint(e: React.MouseEvent<Pointer>) {
        const { offsetX, offsetY } = e.nativeEvent as MouseEvent & { offsetX: number; offsetY: number }
        return point(offsetX, offsetY)
    }
    function windowsPoint(e: React.PointerEvent<Pointer>) {
        const { offsetX, offsetY, clientX, clientY } = e.nativeEvent as unknown as WindowsPointer
        const from = corner.current ?? { x: clientX - offsetX, y: clientY - offsetY }
        return { from, at: point(clientX - from.x, clientY - from.y) }
    }
    const nativePoint = (e: GestureResponderEvent) => point(e.nativeEvent.locationX, e.nativeEvent.locationY)
    const handlers = !input ? {} : Platform.OS === 'web' ? {
        onPointerDown(e: React.PointerEvent<Pointer>) {
            if (!e.isPrimary) return
            e.preventDefault()
            e.currentTarget.setPointerCapture(e.pointerId)
            start(webPoint(e), ['left', 'middle', 'right'][e.button])
        },
        onPointerUp(e: React.PointerEvent<Pointer>) {
            if (e.isPrimary) finish(webPoint(e), e.pointerType === 'touch')
        },
        onPointerCancel() { gesture.current = undefined },
        onContextMenu(e: React.MouseEvent) { e.preventDefault() },
        onWheel(e: React.WheelEvent<Pointer>) {
            const at = webPoint(e)
            const horizontal = Math.abs(e.deltaX) > Math.abs(e.deltaY)
            const delta = horizontal ? e.deltaX : e.deltaY
            if (!at || !delta) return
            send({ kind: 'scroll', ...at, amount: Math.min(20, Math.ceil(Math.abs(delta) / (e.deltaMode ? 1 : s.body.lineHeight))),
                direction: horizontal ? delta < 0 ? 'left' : 'right' : delta < 0 ? 'up' : 'down' })
        },
    } : Platform.OS === 'windows' ? {
        onPointerDown(e: React.PointerEvent<Pointer>) {
            const { isPrimary, button } = e.nativeEvent as unknown as WindowsPointer
            if (!isPrimary) return
            const { from, at } = windowsPoint(e)
            corner.current = from
            start(at, ['left', 'middle', 'right'][button])
        },
        onPointerUp(e: React.PointerEvent<Pointer>) {
            const { isPrimary, pointerType } = e.nativeEvent as unknown as WindowsPointer
            if (!isPrimary) return
            const { at } = windowsPoint(e)
            corner.current = undefined
            finish(at, pointerType === 'touch')
        },
        onPointerCancel() { gesture.current = corner.current = undefined },
        onPointerMove(e: React.PointerEvent<Pointer>) { hover(windowsPoint(e).at) },
        onPointerLeave() { hover() },
    } : {
        onStartShouldSetResponder: () => true,
        onResponderGrant: (e: GestureResponderEvent) => start(nativePoint(e), 'left'),
        onResponderRelease: (e: GestureResponderEvent) => finish(nativePoint(e), true),
        onResponderTerminate: () => { gesture.current = undefined },
    }
    return (
        <View ref={area} {...handlers as React.ComponentProps<typeof View>}
            onLayout={e => { size.current = e.nativeEvent.layout }}
            style={{ width: '100%', aspectRatio: frame.width / frame.height,
                ...(Platform.OS === 'web' && input ? { touchAction: 'none', cursor: 'crosshair' } : {}) } as ViewStyle}>
            <View pointerEvents="none" style={s.fill}>
                {/* Windows keeps the size of the first picture, so another size needs a new view. */}
                <Image key={Platform.OS === 'windows' ? frame.width + 'x' + frame.height : undefined}
                    accessible accessibilityLabel={name + (input ? ' screen, exclusive control' : ' screen, view only')}
                    source={{ uri: frame.screenshot }} style={s.fill} resizeMode="stretch" onLoad={ready} onError={failed} />
            </View>
        </View>
    )
}
