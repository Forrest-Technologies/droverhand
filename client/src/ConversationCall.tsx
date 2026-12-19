import React, { useEffect, useRef, useState } from 'react'
import {
    AccessibilityInfo,
    AppState,
    Keyboard,
    Platform,
    ScrollView,
    StyleSheet,
    View,
    useWindowDimensions,
} from 'react-native'
import type { AppleCallView } from './appleCall'
import type { Bot, Request } from './client'
import { LiveAvatar } from './LiveAvatar'
import { useTheme } from './theme'
import { Button, Face, Icon, T, s } from './ui'

type Status = { available: boolean; videoAvailable: boolean; view: AppleCallView | null }
type Action = 'startCall' | 'muteCall' | 'videoCall' | 'endCall' | 'callStatus'
type Props = {
    request: Request
    thread: string
    bot?: Bot
    header: (dial?: React.ReactNode) => React.ReactNode
    expand: (expanded: boolean) => void
}
const pollMs = 300
const states: Record<string, string> = {
    connecting: 'Connecting…',
    listening: 'Listening',
    muted: 'Muted',
    thinking: 'Thinking',
    speaking: 'Speaking',
    'not-started': 'Couldn’t start the call',
    ended: 'Call ended',
}

export default function ConversationCall({ request, thread, bot, header, expand }: Props) {
    const c = useTheme()
    const { height, width, fontScale } = useWindowDimensions()
    const [mode, setMode] = useState<'chat' | 'full' | 'compact'>('chat')
    const [status, setStatus] = useState<Status>()
    const [failed, setFailed] = useState<'not-started' | 'ended'>()
    const [pending, setPending] = useState<Action>()
    const [error, setError] = useState('')
    const [captions, showCaptions] = useState(true)
    const [reduced, reduce] = useState(true)
    const revision = useRef(0)
    const active = useRef(false)
    const focus = useRef<React.ComponentRef<typeof View>>(null)
    const transcript = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const view = status?.view
    const phase = failed ?? view?.phase ?? 'connecting'
    const stopped = phase === 'ended' || phase === 'not-started'
    const compact = mode === 'compact'
    const muted = !!view?.audio.muted
    const video = !!view?.videoRequested
    const moving = video && status?.videoAvailable && !reduced && view?.face === 'live' && !stopped
    const state = pending === 'endCall' ? 'Hanging up…' : states[phase]
    const label = muted && phase !== 'muted' && !stopped ? state + ', mic muted' : state
    const inChat = mode === 'chat'
    useEffect(() => {
        if (!inChat && Platform.OS === 'ios') AccessibilityInfo.announceForAccessibility(label)
    }, [inChat, label])

    function display(next: typeof mode) {
        setMode(next)
        expand(next === 'full')
        requestAnimationFrame(() => focus.current?.focus())
    }

    useEffect(() => {
        const id = ++revision.current
        request<Status>('callStatus', { thread })
            .then((result) => {
                if (id === revision.current && result?.available) setStatus(result)
            })
            .catch(() => {}) // Hosts without a call binding do not offer the action.
        const background = AppState.addEventListener('change', (state) => {
            if (state === 'background' && active.current) void send('endCall')
        })
        return () => {
            ++revision.current
            background.remove()
            if (active.current) void request('endCall', { thread }).catch(() => {})
        }
    }, [request, thread])

    useEffect(() => {
        if (inChat) return
        let current = true
        AccessibilityInfo.isReduceMotionEnabled().then((value) => {
            if (current) reduce(value)
        })
        const listener = AccessibilityInfo.addEventListener('reduceMotionChanged', reduce)
        return () => {
            current = false
            listener.remove()
        }
    }, [inChat])

    // The host keeps the terminal view until released. Keep its explanation locally
    // and release the session before offering another attempt.
    async function release(id: number) {
        try {
            await request('endCall', { thread })
            if (revision.current !== id) return false
            active.current = false
            return true
        } catch {
            if (revision.current === id) {
                setError('Couldn’t confirm the call ended. Hang up again.')
                display('full')
            }
            return false
        }
    }

    async function send(action: Action, args = {}) {
        const id = ++revision.current
        if (action !== 'callStatus') {
            setPending(action)
            setError('')
        }
        if (action === 'startCall') {
            Keyboard.dismiss()
            setFailed(undefined)
            active.current = true
            setStatus((value) => value && { ...value, view: null })
            display('full')
        }
        try {
            const next = await request<Status>(action, { thread, ...args })
            if (revision.current !== id) return
            if (action === 'endCall' || !next?.available || !next.view || next.view.phase === 'idle') {
                active.current = false
                setStatus(next)
                display('chat')
                return
            }
            if (next.view.phase === 'ended' || next.view.phase === 'not-started') {
                if (!(await release(id))) return
                setError('')
                display('full')
            }
            setStatus({ ...next })
        } catch {
            if (revision.current !== id) return
            if (action === 'startCall' || action === 'callStatus') {
                if (!(await release(id))) return
                setStatus((value) => value && { ...value, view: null })
                setFailed(action === 'startCall' ? 'not-started' : 'ended')
                setError(
                    action === 'startCall'
                        ? 'Check your connection and microphone access, then try again.'
                        : 'The call was disconnected. Try again.',
                )
            } else {
                setError(
                    action === 'endCall'
                        ? 'Couldn’t hang up. Try again.'
                        : 'Couldn’t change the call. Try again.',
                )
            }
            display('full')
        } finally {
            if (revision.current === id) setPending(undefined)
        }
    }

    const poll = React.useEffectEvent(() => send('callStatus'))
    useEffect(() => {
        if (!active.current || pending) return
        const id = revision.current
        const timer = setTimeout(() => {
            if (id === revision.current) void poll()
        }, pollMs)
        return () => clearTimeout(timer)
    }, [status, pending, error])

    const changeVideo = React.useEffectEvent(() => send('videoCall', { on: false }))
    useEffect(() => {
        if (active.current && reduced && video && !pending && !error) void changeVideo()
    }, [video, reduced, pending, error])

    const start = () => {
        if (!active.current) void send('startCall', { video: false })
    }
    if (mode === 'chat') {
        if (!status?.available || !bot || bot.status === 'paused') return header()
        return header(
            <Button ref={focus} title={'Call ' + bot.name} press={start}>
                <Icon name="Phone" color={c.ink} />
            </Button>,
        )
    }

    const name = bot?.name
    const controls = (
        <View style={[s.row, { justifyContent: 'center', gap: compact ? 0 : 8, flexWrap: 'wrap' }]}>
            {!stopped && phase !== 'connecting' && (
                <>
                    <Button
                        title={muted ? 'Unmute' : 'Mute'}
                        active={muted}
                        disabled={!!pending}
                        style={
                            compact
                                ? undefined
                                : [styles.action, { backgroundColor: muted ? c.over : c.card }]
                        }
                        press={() => send('muteCall', { muted: !muted })}
                    >
                        <Icon
                            name={muted ? 'MicrophoneOff' : 'Microphone'}
                            color={muted ? c.live : c.ink}
                        />
                        {!compact && (
                            <T kind="sub" color={c.ink}>
                                {muted ? 'Unmute' : 'Mute'}
                            </T>
                        )}
                    </Button>
                    {!compact && status?.videoAvailable && !reduced && (
                        <Button
                            title={video ? 'Turn off video' : 'Turn on video'}
                            active={video}
                            disabled={!!pending}
                            style={[styles.action, { backgroundColor: video ? c.over : c.card }]}
                            press={() => send('videoCall', { on: !video })}
                        >
                            <Icon name={video ? 'Camera' : 'CameraOff'} color={video ? c.live : c.ink} />
                            <T kind="sub" color={c.ink}>
                                {video ? 'Video off' : 'Video on'}
                            </T>
                        </Button>
                    )}
                    {!compact && (
                        <Button
                            title={captions ? 'Hide captions' : 'Show captions'}
                            active={captions}
                            style={[styles.action, { backgroundColor: captions ? c.over : c.card }]}
                            press={() => showCaptions(!captions)}
                        >
                            <Icon name="Chats" color={captions ? c.live : c.ink} />
                            <T kind="sub" color={c.ink}>
                                Captions
                            </T>
                        </Button>
                    )}
                </>
            )}
            {stopped ? (
                <>
                    <Button ref={focus} title="Back to chat" press={() => display('chat')} />
                    <Button primary title="Call again" press={start} />
                </>
            ) : (
                <Button
                    title="Hang up"
                    disabled={pending === 'endCall'}
                    press={() => send('endCall')}
                    style={[!compact && styles.action, { backgroundColor: c.error }]}
                >
                    <Icon name="PhoneDown" color={c.base} />
                    {!compact && (
                        <T kind="sub" color={c.base}>
                            Hang up
                        </T>
                    )}
                </Button>
            )}
        </View>
    )
    const statusLine = (
        <View accessibilityLiveRegion="polite">
            <T kind={compact ? 'sub' : 'chatName'} center={!compact} color={stopped ? c.sub : c.live}>
                {label}
            </T>
        </View>
    )
    if (compact)
        return (
            <View style={[s.bar, { backgroundColor: c.panel, borderColor: c.line }]}>
                <Face bot={bot} />
                <View style={s.fill}>
                    <T one kind="name">
                        {name}
                    </T>
                    {statusLine}
                </View>
                <Button ref={focus} title="Expand call" press={() => display('full')}>
                    <Icon name="Expand" color={c.ink} />
                </Button>
                {controls}
            </View>
        )

    const small = height < 500 || fontScale > 1.5
    const lineHeight = s.body.lineHeight * fontScale
    const captionLines = Math.max(1, Math.floor(height / (small ? 6 : 4) / lineHeight))
    const problem = error || view?.problem
    return (
        <View style={[s.fill, styles.stage]}>
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="chatName" one>
                        {name}
                    </T>
                </View>
                {!stopped && (
                    <Button ref={focus} title="Minimize call" press={() => display('compact')}>
                        <Icon name="Shrink" color={c.ink} />
                    </Button>
                )}
            </View>
            <ScrollView style={s.fill} contentContainerStyle={styles.content}>
                <View style={[s.center, styles.portrait, { backgroundColor: c.panel }]}>
                    <Face
                        bot={bot}
                        full
                        size={small ? 88 : Math.min(212, width / 2, height / 4)}
                        pose={
                            phase === 'speaking'
                                ? 'Talking'
                                : phase === 'listening'
                                  ? 'Listening'
                                  : undefined
                        }
                        working={
                            !stopped &&
                            !reduced &&
                            !moving &&
                            (phase === 'thinking' || phase === 'speaking')
                        }
                    />
                    {moving && (
                        <LiveAvatar style={[StyleSheet.absoluteFill, { backgroundColor: c.panel }]} />
                    )}
                </View>
                {statusLine}
                {!!problem && (
                    <View accessibilityRole="alert">
                        <T center color={c.error}>
                            {problem}
                        </T>
                    </View>
                )}
                {!!view?.note && !stopped && (
                    <T center kind="sub">
                        {view.note}
                    </T>
                )}
                {captions && !!(view?.personWords || view?.botWords) && (
                    <ScrollView
                        ref={transcript}
                        nestedScrollEnabled
                        style={{ flexGrow: 0, maxHeight: captionLines * lineHeight }}
                        {...(Platform.OS === 'web' ? { tabIndex: 0 as const } : {})}
                        onContentSizeChange={() => transcript.current?.scrollToEnd({ animated: false })}
                    >
                        <View accessibilityLiveRegion="polite" style={s.group}>
                            {!!view.personWords && (
                                <T center select color={c.sub}>
                                    You: {view.personWords}
                                </T>
                            )}
                            {!!view.botWords && (
                                <T center select>
                                    {name}: {view.botWords}
                                </T>
                            )}
                        </View>
                    </ScrollView>
                )}
            </ScrollView>
            {controls}
        </View>
    )
}

const styles = StyleSheet.create({
    stage: { alignSelf: 'center', width: '100%', maxWidth: 790, padding: 12, gap: 12 },
    content: { flexGrow: 1, gap: 16, paddingBottom: 8 },
    portrait: { flexGrow: 1, padding: 12, borderRadius: 18, overflow: 'hidden' },
    action: { minWidth: 72, paddingHorizontal: 6, paddingVertical: 10, gap: 4 },
})
