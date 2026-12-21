import { ScreenModal } from './ScreenNavigation'
import React, { useEffect, useRef, useState } from 'react'
import { AppState, SafeAreaView, ScrollView, View } from 'react-native'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import { SpeechButton, useSpeech } from './SpeechBar'
import { useTheme } from './theme'
import { Button, Icon, Input, Problem, T, s } from './ui'
import { SlotEditor } from './VoiceEditor'
import type { VoiceChoice } from './botDefinition'
import type { VoiceOptions } from './voiceOptions'
import {
    providerLabel,
    sameChoice,
    StaleAvatarSettings,
    StaleVoiceSettings,
    voiceSettingsOf,
    voiceSlotNames,
    VoiceSettingsProblem,
    type AvatarServiceProvider,
    type AvatarServiceSettings,
    type VoiceSlotName,
} from './voiceSettings'

const titles = { listen: 'Listens with', speak: 'Speaks with', live: 'Live calls with' }
const actions = {
    listen: 'Change dictation model',
    speak: 'Change read aloud model',
    live: 'Change live call model',
}
type Props = {
    request: Request
    manage: boolean
    space: string
    connections: () => void
    close: () => void
}

export default function SpaceVoice({ request, manage, space, close, connections }: Props) {
    const c = useTheme()
    const read = useOptions<VoiceOptions>(request, 'voiceOptions', {})
    const [saved, update] = useState<VoiceOptions>()
    const options = saved ?? read.data
    const [slot, open] = useState<VoiceSlotName>()
    const [choice, choose] = useState<VoiceChoice | null>(null)
    const [advanced, expand] = useState(false)
    const [error, report] = useState('')
    const [saving, busy] = useState(false)
    const pending = useRef(false)
    const previous = options && voiceSettingsOf(options)
    const dirty = !!slot && !!previous && !sameChoice(previous[slot], choice)
    const { controls, state } = useSpeech(request, 'settings')
    const limits = options?.limits

    function select(name?: VoiceSlotName) {
        controls?.stop()
        report('')
        open(name)
        choose(name && previous ? previous[name] : null)
    }

    async function save() {
        if (!slot || !manage || !dirty || pending.current) return
        pending.current = true
        busy(true)
        controls?.stop()
        report('')
        try {
            const result = await request<VoiceOptions>('saveVoiceSettings', {
                previous,
                edits: { [slot]: choice },
            })
            update(result)
            open(undefined)
        } catch (error) {
            if (error instanceof StaleVoiceSettings) {
                update(error.current)
                open(undefined)
                report('The space voice changed. Review the latest choices and try again.')
            } else report('Couldn’t save this choice. Check the model and try again.')
        } finally {
            busy(false)
            pending.current = false
        }
    }

    function back() {
        if (pending.current) return
        if (slot) select()
        else close()
    }

    function review() {
        close()
        connections()
    }

    const empty =
        options && voiceSlotNames.every((key) => !options[key].selected && !options[key].sources.length)
    return (
        <ScreenModal
            visible
            presentationStyle="pageSheet"
            supportedOrientations={['portrait', 'landscape']}
            onRequestClose={back}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <SpeechButton title={slot ? 'Cancel' : 'Close'} icon="×" disabled={saving} press={back} />
                    <View style={s.fill}>
                        <T one kind="name">
                            {slot ? titles[slot] : 'Voice'}
                        </T>
                        <T one kind="sub">
                            {space}
                        </T>
                    </View>
                    {slot && (
                        <Button
                            primary
                            title={saving ? 'Saving…' : 'Save'}
                            disabled={!dirty || saving}
                            press={save}
                        />
                    )}
                </View>
                <ScrollView
                    contentContainerStyle={s.page}
                    automaticallyAdjustKeyboardInsets
                    keyboardShouldPersistTaps="handled"
                >
                    {read.notice}
                    {!!error && <Problem text={error} />}
                    {empty && (
                        <>
                            <T>Voice needs a speech model.</T>
                            {manage ? (
                                <Button title="Connect one" press={review} />
                            ) : (
                                <T kind="sub">Ask a space admin to connect one.</T>
                            )}
                        </>
                    )}
                    {options &&
                        !empty &&
                        voiceSlotNames.map((name) => {
                            if (slot && name !== slot) return null
                            const { sources, selected } = options[name]
                            const canChoose =
                                manage && sources.some((item) => !!item.connectionId && !item.isServer)
                            const playing = state.phase === 'playing' && state.id === name
                            const sample = slot ? choice : null
                            const canPreview = sample || (selected && (!slot || selected.automatic))
                            const body = (
                                <View style={s.fill}>
                                    <T kind="name">{titles[name]}</T>
                                    {selected ? (
                                        <>
                                            <T lines={2}>
                                                {selected.automatic && 'Automatic — '}
                                                {selected.isServer ? 'This server' : selected.connectionName}
                                            </T>
                                            <T one kind="mono" color={c.sub}>
                                                {selected.model}
                                            </T>
                                            {!!selected.voice && (
                                                <T kind="mono" one>
                                                    {selected.voice}
                                                </T>
                                            )}
                                            {selected.isPrivateAddress && <T kind="sub">On your network</T>}
                                        </>
                                    ) : (
                                        <T kind="sub">
                                            {sources.length
                                                ? 'Choose a working model'
                                                : 'No compatible model'}
                                        </T>
                                    )}
                                </View>
                            )
                            return (
                                <View
                                    key={name}
                                    style={
                                        slot
                                            ? s.group
                                            : [
                                                  s.panel,
                                                  s.row,
                                                  { backgroundColor: c.panel },
                                                  canChoose && { padding: s.panel.gap },
                                              ]
                                    }
                                >
                                    {slot ? (
                                        <SlotEditor
                                            request={request}
                                            slot={options[name]}
                                            spaceSlot={name}
                                            value={choice}
                                            disabled={saving}
                                            change={(value) => {
                                                controls?.stop()
                                                choose(value)
                                                report('')
                                            }}
                                        />
                                    ) : canChoose ? (
                                        <Button
                                            title={actions[name]}
                                            style={[s.item, s.fill]}
                                            press={() => select(name)}
                                        >
                                            {body}
                                            <Icon name="Next" color={c.sub} />
                                        </Button>
                                    ) : (
                                        body
                                    )}
                                    {controls && name !== 'listen' && canPreview && (
                                        <SpeechButton
                                            title={playing ? 'Stop sample' : 'Play a sample'}
                                            style={s.row}
                                            disabled={saving || state.phase === 'call'}
                                            press={() =>
                                                playing
                                                    ? controls.stop()
                                                    : controls.play(
                                                          request,
                                                          { sample: name, choice: sample },
                                                          options.limits,
                                                      )
                                            }
                                        >
                                            <Icon
                                                name={playing ? 'Stop' : 'Play'}
                                                color={playing ? c.live : c.intent}
                                            />
                                            {!!slot && <T>{playing ? 'Stop sample' : 'Play a sample'}</T>}
                                        </SpeechButton>
                                    )}
                                </View>
                            )
                        })}
                    {state.phase === 'idle' && !!state.error && <Problem text={state.error} />}
                    {!slot && (
                        <>
                            {limits && (
                                <Button
                                    title="Advanced"
                                    active={advanced}
                                    style={s.item}
                                    press={() => expand(!advanced)}
                                >
                                    <View style={s.fill}>
                                        <T kind="name">Advanced</T>
                                    </View>
                                    <T kind="sub">{advanced ? 'Hide limits' : 'Show limits'}</T>
                                </Button>
                            )}
                            {advanced && limits && (
                                <View style={s.group}>
                                    <T>
                                        Recording limit —{' '}
                                        {limits.maxRecordingBytes?.toLocaleString() ?? 'No server limit'}
                                        {limits.maxRecordingBytes && ' bytes'}
                                    </T>
                                    <T>
                                        Read aloud limit —{' '}
                                        {limits.maxReadAloudCharacters?.toLocaleString() ?? 'No server limit'}
                                        {limits.maxReadAloudCharacters && ' characters'}
                                    </T>
                                    <T>
                                        Call limit — {limits.maxCallMinutes ?? 'No server limit'}
                                        {limits.maxCallMinutes && ' minutes'}
                                    </T>
                                    {options.cellular?.selected && (
                                        <T one>Phone calls — {options.cellular.selected.model}</T>
                                    )}
                                    {manage && !empty && <Button title="Review connections" press={review} />}
                                </View>
                            )}
                            {manage && (
                                <>
                                    <T kind="chatName">Avatar services</T>
                                    <AvatarService request={request} provider="simli" />
                                    <AvatarService request={request} provider="talkingAvatar" />
                                </>
                            )}
                        </>
                    )}
                </ScrollView>
            </SafeAreaView>
        </ScreenModal>
    )
}

function AvatarService({ request, provider }: { request: Request; provider: AvatarServiceProvider }) {
    const c = useTheme()
    const label = providerLabel(provider)
    const action = provider === 'simli' ? 'SimliKey' : 'TalkingAvatarKey'
    const read = useOptions<AvatarServiceSettings>(request, provider + 'Settings', {})
    const [saved, update] = useState<AvatarServiceSettings>()
    const settings = saved ?? read.data
    const [mode, change] = useState<'save' | 'delete'>()
    const [key, setKey] = useState('')
    const [error, report] = useState('')
    const [saving, busy] = useState(false)
    const pending = useRef(false)
    function reset() {
        setKey('')
        change(undefined)
        report('')
    }
    useEffect(() => {
        const listener = AppState.addEventListener('change', (state) => {
            if (state === 'background') reset()
        })
        return () => listener.remove()
    }, [])
    async function submit() {
        if (!mode || !settings || pending.current) return
        pending.current = true
        busy(true)
        setKey('')
        report('')
        try {
            update(
                await request<AvatarServiceSettings>(mode + action, {
                    previous: settings,
                    ...(mode === 'save' ? { apiKey: key } : {}),
                }),
            )
            change(undefined)
        } catch (error) {
            if (error instanceof StaleAvatarSettings) {
                update(error.current)
                change(undefined)
                report('The service changed. Review its current status and try again.')
            } else if (error instanceof VoiceSettingsProblem) report(error.message)
            else
                report(
                    mode === 'save'
                        ? 'Couldn’t save the key. Check it and try again.'
                        : 'Couldn’t remove the key. Try again.',
                )
        } finally {
            pending.current = false
            busy(false)
        }
    }
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <View style={s.fill}>
                    <T kind="name">{label}</T>
                    {settings && (
                        <T kind="sub">
                            {!settings.available
                                ? 'Disabled on this server'
                                : settings.connected
                                  ? 'Connected'
                                  : 'No key saved'}
                        </T>
                    )}
                </View>
                {!mode && settings?.available && (
                    <Button
                        title={(settings.connected ? 'Replace ' : 'Add ') + label + ' key'}
                        press={() => {
                            reset()
                            change('save')
                        }}
                    >
                        <T color={c.intent} kind="name">
                            {settings.connected ? 'Replace key' : 'Add key'}
                        </T>
                    </Button>
                )}
                {!mode && settings?.connected && (
                    <SpeechButton
                        title={'Remove ' + label + ' key'}
                        press={() => {
                            reset()
                            change('delete')
                        }}
                    >
                        <Icon name="Trash" color={c.error} />
                    </SpeechButton>
                )}
            </View>
            {read.notice}
            {mode === 'save' && (
                <Input
                    label={label + ' API key'}
                    secureTextEntry
                    autoComplete="off"
                    importantForAutofill="no"
                    autoCapitalize="none"
                    autoCorrect={false}
                    editable={!saving}
                    value={key}
                    onChangeText={setKey}
                    onSubmitEditing={submit}
                />
            )}
            {mode === 'delete' && (
                <T>
                    Remove this key for everyone in the space? Bots using {label} will lose their live
                    avatars.
                </T>
            )}
            {!!error && <Problem text={error} />}
            {mode && (
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="Cancel" disabled={saving} press={reset} />
                    <Button
                        title={saving ? 'Working…' : mode === 'save' ? 'Save key' : 'Confirm removal'}
                        disabled={saving || (mode === 'save' && !key.trim())}
                        press={submit}
                    >
                        <T color={mode === 'delete' ? c.error : c.intent} kind="name">
                            {saving ? 'Working…' : mode === 'save' ? 'Save key' : 'Confirm removal'}
                        </T>
                    </Button>
                </View>
            )}
        </View>
    )
}
