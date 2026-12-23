import React, { useState } from 'react'
import { View } from 'react-native'
import type { BotVoice, VoiceChoice } from './botDefinition'
import type { BotAvatarView, SimliFace, VoiceOption } from './botVoice'
import type { VoiceLimits, VoiceOptions, VoiceSlot } from './voiceOptions'
import type { Request } from './client'
import { Button, Input, Problem, T, s } from './ui'
import { Choices, useOptions } from './EditorChoices'
import { useSpeech, VoiceSampleButton } from './SpeechBar'
import { useTheme } from './theme'

type Props = { request: Request; disabled: boolean }

const titles = { speak: 'Read aloud', live: 'Live calls' }
export function VoiceEditor({
    request,
    disabled,
    slots,
    change,
    viewSpace,
}: Props & {
    slots: BotVoice
    change: (slots: BotVoice) => void
    viewSpace: () => void
}) {
    const { data, notice } = useOptions<VoiceOptions>(request, 'voiceOptions', {})
    const [opened, open] = useState<keyof BotVoice>()
    const c = useTheme()
    return (
        <>
            {notice}
            {(['speak', 'live'] as const).map((key) => {
                const slot = slots[key]
                const current = slot ?? data?.[key].selected
                const source = slot ? 'This bot' : 'Space default'
                const detail = current?.voice || current?.model
                const summary = detail ? source + ' — ' + detail : source
                const expanded = opened === key
                return (
                    <View key={key} style={s.group}>
                        <Button
                            title={titles[key] + ', ' + summary}
                            active={expanded}
                            style={s.item}
                            press={() => open(expanded ? undefined : key)}
                        >
                            <View style={s.fill}>
                                <T kind="name">{titles[key]}</T>
                                <T kind="sub" one>
                                    {summary}
                                </T>
                            </View>
                            <T kind="sub" color={c.intent}>
                                {expanded ? 'Close' : 'Change'}
                            </T>
                        </Button>
                        {expanded && data && (
                            <SlotEditor
                                request={request}
                                disabled={disabled}
                                slot={data[key]}
                                preview={{ name: key, limits: data.limits }}
                                value={slot}
                                change={(value) => change({ ...slots, [key]: value })}
                            />
                        )}
                    </View>
                )
            })}
            <Button title="View space voices" press={viewSpace} />
        </>
    )
}

type Preview = { name: keyof BotVoice; limits: VoiceLimits }

function BotVoiceSample({ request, name, choice, limits }: Preview & {
    request: Request
    choice: VoiceChoice | null
}) {
    const speech = useSpeech(request, name)
    const { state } = speech
    return (
        <>
            <VoiceSampleButton {...{ request, speech, name, choice, limits }} />
            {state.phase === 'idle' && !!state.error && <Problem text={state.error} />}
        </>
    )
}

export function SlotEditor({
    request,
    disabled,
    slot,
    spaceSlot,
    preview,
    value,
    change,
}: Props & {
    spaceSlot?: import('./voiceSettings').VoiceSlotName | 'cellular'
    preview?: Preview
    slot: VoiceSlot
    value: VoiceChoice | null
    change: (choice: VoiceChoice | null) => void
}) {
    const [custom, showCustom] = useState(false)
    const sources = slot.sources.filter((source) => source.connectionId && !source.isServer)
    if (spaceSlot) sources.sort((a, b) => a.connectionName.localeCompare(b.connectionName) || a.model.localeCompare(b.model))
    const index = sources.findIndex(
        (source) => source.connectionId === value?.connectionId && source.model === value.model,
    )
    const source = sources[index]
    const { data, notice } = useOptions<VoiceOption[]>(
        request,
        'listVoices',
        spaceSlot !== 'listen' && source && value ? { connectionId: value.connectionId, model: value.model } : null,
    )
    return (
        <>
            <Choices
                title="Speech model"
                value={value ? String(index) : ''}
                disabled={disabled}
                items={[
                    {
                        value: '',
                        label: spaceSlot ? 'Automatic' : 'Use space default',
                        detail: !spaceSlot || slot.selected?.automatic ? slot.selected?.voice || slot.selected?.model : undefined,
                    },
                    ...sources.map((item, i) => ({
                        value: String(i),
                        label: item.connectionName,
                        note: spaceSlot && item.isPrivateAddress ? 'On your network' : undefined,
                        detail: item.model,
                    })),
                ]}
                choose={(id) => {
                    showCustom(false)
                    if (id === '') return change(null)
                    if (id === String(index)) return
                    const item = sources[Number(id)]
                    if (item.connectionId)
                        change({ connectionId: item.connectionId, model: item.model, voice: null })
                }}
            />
            {!spaceSlot && !sources.length && <T kind="sub">This space has no connected model for a separate voice.</T>}
            {value && !source && (
                <T kind="sub">
                    {spaceSlot
                        ? 'The saved model is unavailable. Choose another model or Automatic.'
                        : 'The saved model is unavailable. Choose another or use the space default.'}
                </T>
            )}
            {!spaceSlot && source?.isPrivateAddress && <T kind="sub">This connection uses a private address.</T>}
            {notice}
            {spaceSlot !== 'listen' && source && value && (
                <>
                    {data && data.length > 0 && (
                        <Choices
                            title="Voice"
                            disabled={disabled}
                            value={value.voice ?? ''}
                            items={[
                                { value: '', label: 'Model default' },
                                ...data.map((v) => ({ value: v.id, label: v.name })),
                            ]}
                            choose={(voice) => {
                                showCustom(false)
                                change({ ...value, voice: voice || null })
                            }}
                        />
                    )}
                    {data?.length === 0 && (
                        <T kind="sub">No voices listed. Leave the choice to the model.</T>
                    )}
                    {source.allowCustomVoice &&
                        (!!data?.length &&
                        !custom &&
                        (!value.voice || data.some((item) => item.id === value.voice)) ? (
                            <Button
                                title="Enter a voice ID"
                                disabled={disabled}
                                press={() => showCustom(true)}
                            />
                        ) : (
                            <>
                                <T kind="name">Voice ID</T>
                                <Input
                                    label="Voice ID"
                                    value={value.voice ?? ''}
                                    maxLength={200}
                                    autoCorrect={false}
                                    autoCapitalize="none"
                                    editable={!disabled}
                                    placeholder="Model default"
                                    onChangeText={(voice) => change({ ...value, voice: voice || null })}
                                />
                            </>
                        ))}
                </>
            )}
            {preview && !disabled && (value ? source : slot.selected) && (
                <BotVoiceSample
                    key={JSON.stringify([preview.name, value])}
                    request={request}
                    choice={value}
                    {...preview}
                />
            )}
        </>
    )
}

export type FaceDraft = { provider: 'simli' | 'talking' | 'none'; id: string }
export function AvatarEditor({
    request,
    disabled,
    bot,
    face,
    change,
    portrait,
    review,
    problem,
}: Props & {
    bot: string
    face: FaceDraft
    change: (face: FaceDraft) => void
    portrait: React.ReactNode
    review: () => void
    problem?: string
}) {
    const { data, notice } = useOptions<BotAvatarView>(request, 'botAvatar', { bot })
    const [manual, enter] = useState(false)
    const simli = data?.simli.available && data.simli.connected
    const talking = data?.talkingAvatar.available && data.talkingAvatar.connected
    const list = useOptions<SimliFace[]>(
        request,
        'listSimliFaces',
        simli && face.provider === 'simli' ? {} : null,
    )
    const enabled = face.provider === 'simli' ? simli : talking
    const title = face.provider === 'simli' ? 'Simli face ID' : 'Talking Avatar ID'
    return (
        <>
            <View style={s.row}>
                {portrait}
                <View style={s.fill}>
                    <T kind="name">Still look</T>
                    <T kind="sub">Choosing a video face keeps this portrait.</T>
                </View>
            </View>
            {notice}
            {data && (
                <>
                    {(simli || talking || face.provider !== 'none') && (
                        <Choices
                            title="Expanded calls"
                            disabled={disabled}
                            value={face.provider}
                            items={[
                                { value: 'none', label: 'Voice only' },
                                ...(simli ? [{ value: 'simli', label: 'Simli' }] : []),
                                ...(talking ? [{ value: 'talking', label: 'Talking Avatar' }] : []),
                            ]}
                            choose={(provider) => {
                                enter(false)
                                if (
                                    provider !== face.provider &&
                                    (provider === 'simli' || provider === 'talking' || provider === 'none')
                                )
                                    change({ provider, id: '' })
                            }}
                        />
                    )}
                    {!simli && !talking && (
                        <T kind="sub">No live avatar service is connected in this space.</T>
                    )}
                    {face.provider !== 'none' &&
                        (enabled ? (
                            <>
                                {list.notice}
                                {!!list.data?.length && (
                                    <Choices
                                        title="Face"
                                        value={face.id}
                                        disabled={disabled}
                                        items={list.data.map((item) => ({
                                            value: item.id,
                                            label: item.name,
                                        }))}
                                        choose={(id) => {
                                            enter(false)
                                            change({ provider: 'simli', id })
                                        }}
                                    />
                                )}
                                {!!list.data?.length &&
                                !manual &&
                                (!face.id || list.data.some((item) => item.id === face.id)) ? (
                                    <Button
                                        title="Enter a face ID"
                                        disabled={disabled}
                                        press={() => enter(true)}
                                    />
                                ) : (
                                    <>
                                        <T kind="name">{title}</T>
                                        <Input
                                            label={title}
                                            value={face.id}
                                            onChangeText={(id) => change({ ...face, id })}
                                            autoCorrect={false}
                                            autoCapitalize="none"
                                            editable={!disabled}
                                        />
                                    </>
                                )}
                                {!!problem &&
                                    (face.id.trim() ? (
                                        <Problem
                                            text={
                                                face.provider === 'simli'
                                                    ? 'Enter a valid Simli face ID.'
                                                    : 'Use up to 100 letters, digits, underscores or hyphens.'
                                            }
                                        />
                                    ) : (
                                        <T kind="sub">
                                            {face.provider === 'simli'
                                                ? 'Choose a face or enter its ID.'
                                                : 'Enter an avatar ID or select Voice only.'}
                                        </T>
                                    ))}
                            </>
                        ) : (
                            <T>The saved face is unavailable. Choose Voice only to remove it.</T>
                        ))}
                </>
            )}
            <Button title="Review still look" press={review} />
        </>
    )
}
