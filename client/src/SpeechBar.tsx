import React, { useEffect, useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { AccessibilityInfo, AppState, Platform, View } from 'react-native'
import { speechControls, type Request } from './client'
import { useTheme } from './theme'
import { Button, Icon, T, s } from './ui'
import type { SpeechControls } from './speechControls'
import type { VoiceChoice } from './botDefinition'
import type { VoiceLimits, VoiceOptions } from './voiceOptions'

const idle = { phase: 'idle', error: undefined } as const
const snapshot = () => idle
const subscribe = () => () => {}

export function useSpeech(request: Request, screen: string) {
    const controls = speechControls()
    const state = useSyncExternalStore<ReturnType<SpeechControls['snapshot']>>(
        controls?.subscribe ?? subscribe,
        controls?.snapshot ?? snapshot,
    )
    useLayoutEffect(() => {
        if (!controls) return
        const leave = () => controls.stop()
        const listener = AppState.addEventListener('change', (next) => {
            if (next === 'background') leave()
        })
        const page = globalThis as {
            addEventListener?: (event: string, fn: () => void) => void
            removeEventListener?: (event: string, fn: () => void) => void
        }
        page.addEventListener?.('pagehide', leave)
        return () => {
            listener.remove()
            page.removeEventListener?.('pagehide', leave)
            leave()
        }
    }, [controls, request, screen])
    return { controls, state }
}

const cachedVoiceOptions = new WeakMap<Request, VoiceOptions>()

export function useChatSpeech(request: Request, screen: string, refresh = 0) {
    const { controls, state } = useSpeech(request, screen)
    const [options, setOptions] = useState<VoiceOptions | undefined>(() => cachedVoiceOptions.get(request))
    useEffect(() => {
        if (!controls) return
        let current = true
        const cached = cachedVoiceOptions.get(request)
        if (cached) setOptions(cached)
        request<VoiceOptions>('voiceOptions').then(
            (value) => {
                cachedVoiceOptions.set(request, value)
                if (current) setOptions(value)
            },
            () => {}, // Chat stays usable without speech. Reloading the conversation retries discovery.
        )
        return () => {
            current = false
        }
    }, [request, controls, refresh])
    const dictating = state.phase === 'opening' || state.phase === 'recording' || state.phase === 'writing'
    return { controls, state, options, dictating }
}

// The web Pressable filters title from the props it forwards to the button.
export function SpeechButton(props: React.ComponentProps<typeof Button>) {
    const label = React.useCallback(
        (node: React.ComponentRef<typeof View> | null) => {
            if (Platform.OS === 'web' && node) {
                const element = node as unknown as { setAttribute: (key: string, value: string) => void }
                element.setAttribute('title', props.title)
            }
        },
        [props.title],
    )
    return <Button {...props} ref={label} />
}

export function VoiceSampleButton({
    request, speech, name, choice, limits, disabled, compact,
}: {
    request: Request
    speech: ReturnType<typeof useSpeech>
    name: 'speak' | 'live'
    choice: VoiceChoice | null
    limits: VoiceLimits
    disabled?: boolean
    compact?: boolean
}) {
    const c = useTheme()
    const { controls, state } = speech
    if (!controls) return null
    const playing = state.phase === 'playing' && state.id === name
    const title = playing ? 'Stop sample' : 'Play a sample'
    return (
        <SpeechButton
            title={title}
            style={s.row}
            disabled={disabled || state.phase === 'call'}
            press={() => playing ? controls.stop() : controls.play(request, { sample: name, choice }, limits)}
        >
            <Icon name={playing ? 'Stop' : 'Play'} color={playing ? c.live : c.intent} />
            {!compact && <T>{title}</T>}
        </SpeechButton>
    )
}

function Elapsed({ started }: { started: number }) {
    const [seconds, set] = useState(0)
    useEffect(() => {
        const timer = setInterval(() => set(Math.floor((Date.now() - started) / 1000)), 1000)
        return () => clearInterval(timer)
    }, [started])
    return (
        <T kind="mono">
            {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}
        </T>
    )
}

export function RecordingBar({ controls, state }: ReturnType<typeof useChatSpeech>) {
    const c = useTheme()
    const active = state.phase === 'recording'
    const label = active
        ? 'Recording'
        : state.phase === 'writing'
          ? 'Writing it down…'
          : 'Opening microphone…'
    useEffect(() => {
        if (Platform.OS === 'ios') AccessibilityInfo.announceForAccessibility(label)
    }, [label])
    return (
        <View style={[s.row, { flexWrap: 'wrap', paddingLeft: s.item.padding, flexGrow: 1, flexShrink: 1 }]}>
            <View accessibilityLiveRegion="polite">
                <T color={c.live} kind="name">
                    {label}
                </T>
            </View>
            {active && <Elapsed started={state.started} />}
            <View style={s.fill} />
            <SpeechButton title="Discard recording" icon="×" press={() => controls?.stop()} />
            {active && (
                <SpeechButton title="Stop recording" primary press={() => controls?.finish()}>
                    <Icon name="Stop" color={c.on} />
                </SpeechButton>
            )}
        </View>
    )
}
