import React, { useState, useEffect } from 'react'
import { ActivityIndicator, Alert, Keyboard, Modal, SafeAreaView, ScrollView, View } from 'react-native'
import { failure, type Request } from './client'
import { changes, moveBlock, type Block, type Rules } from './instructions'
import { initial, editable, type Choice, type Policy } from './approvals'
import Notifications from './Notifications'
import BotDefaultsSettings from './BotDefaultsSettings'
import SpaceRules from './SpaceRules'
import { useTheme } from './theme'
import { SettingSwitch, Button, Input, Problem, Row, T, s } from './ui'
type Personal = { style: string; presets: { name: string; text: string }[]; limit: number }
type Shared = { shared: Rules; blockLimit: number; nameLimit: number; textLimit: number; limit: number }
type Slot = {
    sources: unknown[]
    selected?: {
        connectionName: string
        voice?: string
        model: string
        automatic: boolean
        isServer: boolean
    }
}
type Voice = {
    listen: Slot
    speak: Slot
    live: Slot
    cellular?: Slot
    limits: { maxRecordingBytes?: number; maxReadAloudCharacters?: number; maxCallMinutes?: number }
}
type Props = { request: Request; manage: boolean; space: string; connections: () => void }
const labels = {
    approvals: 'Approvals',
    replyStyle: 'My reply style',
    instructions: 'Shared instructions',
    voiceOptions: 'Voice',
}
type Panel = keyof typeof labels
const wrap = { flexDirection: 'row', flexWrap: 'wrap', gap: 6 } as const
const writing = { minHeight: 120, textAlignVertical: 'top' } as const

export default function Preferences(props: Props) {
    const [panel, open] = useState<Panel>()
    return (
        <>
            <Row
                title={labels.replyStyle}
                detail="Your account across all spaces"
                press={() => open('replyStyle')}
            />
            <Row title={labels.instructions} detail={props.space} press={() => open('instructions')} />
            <BotDefaultsSettings request={props.request} manage={props.manage} space={props.space} />
            {props.manage && <SpaceRules request={props.request} space={props.space} />}
            <Row
                title={labels.approvals}
                detail={'Tool requests in ' + props.space}
                press={() => open('approvals')}
            />
            <Row
                title={labels.voiceOptions}
                detail="Listening, read aloud and calls"
                press={() => open('voiceOptions')}
            />
            <Notifications request={props.request} />
            {panel && <Editor {...props} panel={panel} close={() => open(undefined)} />}
        </>
    )
}
export function Editor({
    panel,
    request,
    manage,
    space,
    close,
    connections,
}: Props & { panel: Panel; close: () => void }) {
    const c = useTheme()
    const [error, problem] = useState(''),
        [retry, refresh] = useState(0),
        [saving, busy] = useState(false)
    const [policy, setPolicy] = useState<Policy>(),
        [choice, choose] = useState<Choice>()
    const [personal, setPersonal] = useState<Personal>(),
        [voice, setVoice] = useState<Voice>()
    const [original, loaded] = useState<Shared>(),
        [style, setStyle] = useState('')
    const [blocks, setBlocks] = useState<Block[]>([]),
        [open, expand] = useState<number>()
    useEffect(() => {
        let active = true
        problem('')
        request<Personal | Shared | Voice | Policy>(panel)
            .then((data) => {
                if (!active) return
                if ('style' in data) {
                    setPersonal(data)
                    setStyle(data.style)
                } else if ('shared' in data) {
                    loaded(data)
                    setStyle(data.shared.defaultStyle)
                    setBlocks(data.shared.blocks)
                } else if ('levels' in data) {
                    setPolicy(data)
                    choose(initial(data))
                } else setVoice(data)
            })
            .catch((e) => {
                if (active) problem(failure(e))
            })
        return () => {
            active = false
        }
    }, [request, panel, retry])
    const edits = original ? changes(original.shared, { defaultStyle: style, blocks }) : {}
    const dirty =
        policy && choice
            ? editable(policy, choice, manage)
            : personal
              ? personal.style !== style
              : !!original && manage && Object.keys(edits).length > 0
    const invalid = blocks.some((v) => !v.name.trim())
    function cancel() {
        if (saving) return
        if (!dirty) {
            close()
            return
        }
        Alert.alert('Discard changes?', undefined, [
            { text: 'Keep editing', style: 'cancel' },
            { text: 'Discard', style: 'destructive', onPress: close },
        ])
    }
    function patch(i: number, change: Partial<Block>) {
        setBlocks(blocks.map((v, j) => (j === i ? { ...v, ...change } : v)))
    }
    function move(i: number, delta: -1 | 1) {
        setBlocks(moveBlock(blocks, i, delta))
        expand(i + delta)
    }
    function remove(i: number) {
        function drop() {
            setBlocks(blocks.filter((_, j) => i !== j))
            expand(undefined)
        }
        Alert.alert('Remove this instruction?', 'Saving will remove it for everyone in this space.', [
            { text: 'Cancel', style: 'cancel' },
            { text: 'Remove', style: 'destructive', onPress: drop },
        ])
    }
    async function save() {
        if (!dirty || invalid || saving) return
        Keyboard.dismiss()
        busy(true)
        problem('')
        try {
            if (policy && choice && manage) await request('setApprovals', { ...choice })
            else if (personal) await request('setReplyStyle', { style, previous: personal.style })
            else if (original && manage)
                await request('setInstructions', { previous: original.shared, edits })
            close()
        } catch (e) {
            problem(failure(e))
            busy(false)
        }
    }
    const waiting = !personal && !original && !voice && !policy
    return (
        <Modal
            visible
            supportedOrientations={['portrait', 'landscape']}
            presentationStyle="pageSheet"
            onRequestClose={cancel}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title="Close" icon="×" disabled={saving} press={cancel} />
                    <View style={s.fill}>
                        <T kind="name" one>
                            {labels[panel]}
                        </T>
                        <T kind="sub" one>
                            {panel === 'replyStyle' ? 'All spaces' : space}
                        </T>
                    </View>
                    {(personal || ((original || policy) && manage)) && (
                        <Button
                            primary
                            title={saving ? 'Saving…' : 'Save'}
                            disabled={saving || !dirty || invalid}
                            press={save}
                        />
                    )}
                </View>
                {error ? (
                    <Problem text={error} retry={waiting ? () => refresh((n) => n + 1) : undefined} />
                ) : (
                    waiting && (
                        <ActivityIndicator accessibilityLabel="Loading settings" color={c.intent} />
                    )
                )}
                <ScrollView
                    contentContainerStyle={s.page}
                    automaticallyAdjustKeyboardInsets
                    keyboardDismissMode="interactive"
                    keyboardShouldPersistTaps="handled"
                    pointerEvents={saving ? 'none' : 'auto'}
                >
                    {policy && choice && (
                        <>
                            <T>{policy.job}</T>
                            {!manage && <T kind="sub">{policy.memberNote}</T>}
                            <T kind="name">Approvals for all bots</T>
                            {policy.levels
                                .filter((l) => l.allowed && (manage || l.value === policy.inForce))
                                .map((l) => (
                                    <Row
                                        key={l.value}
                                        title={l.title}
                                        active={choice.level === l.value}
                                        press={
                                            manage && !saving
                                                ? () => choose({ ...choice, level: l.value })
                                                : undefined
                                        }
                                    />
                                ))}
                            <T>{policy.levels.find((l) => l.value === choice.level)?.detail}</T>
                            {policy.level !== policy.inForce && (
                                <T kind="sub">
                                    Saved choice was “
                                    {policy.levels.find((l) => l.value === policy.level)?.title}”. The
                                    server currently applies “
                                    {policy.levels.find((l) => l.value === policy.inForce)?.title}”.
                                </T>
                            )}
                            {!!policy.floor && <T kind="sub">{policy.floor}</T>}
                            <View style={s.row}>
                                <View style={s.fill}>
                                    <T kind="name">{policy.lockLabel}</T>
                                </View>
                                <SettingSwitch
                                    accessibilityLabel={policy.lockLabel}
                                    value={choice.locked}
                                    disabled={!manage || saving}
                                    onValueChange={(locked) => choose({ ...choice, locked })}
                                />
                            </View>
                            <T kind="sub">
                                {choice.locked
                                    ? 'Bots can ask more often, but can’t ask less often.'
                                    : policy.lockAbout}
                            </T>
                            <T kind="sub">{policy.unchanged}</T>
                        </>
                    )}
                    {personal && (
                        <>
                            <T>How should bots write back to you?</T>
                            <Input
                                label="Your reply style"
                                style={writing}
                                multiline
                                value={style}
                                onChangeText={setStyle}
                                maxLength={personal.limit}
                                editable={!saving}
                            />
                            <T kind="sub">Leave this blank to follow each space’s default.</T>
                            <T kind="name">Start with a preset</T>
                            <View style={wrap}>
                                {personal.presets.map((v) => (
                                    <Button
                                        title={v.name}
                                        key={v.name}
                                        active={style === v.text}
                                        press={() => setStyle(v.text)}
                                    />
                                ))}
                            </View>
                            {!!style && <Button title="Use space defaults" press={() => setStyle('')} />}
                        </>
                    )}
                    {original && (
                        <>
                            <T kind="name">Default reply style</T>
                            {manage ? (
                                <Input
                                    label="Style for members without a personal preference"
                                    style={writing}
                                    multiline
                                    value={style}
                                    maxLength={original.limit}
                                    onChangeText={setStyle}
                                    editable={!saving}
                                />
                            ) : (
                                <T select>{style || 'No default set'}</T>
                            )}
                            <T kind="name">Instructions for bots</T>
                            <T kind="sub">
                                Bots read enabled instructions in order unless they opt out.
                                {!manage ? ' Only space admins can make changes.' : ''}
                            </T>
                            {!blocks.length && <T>No shared instructions yet.</T>}
                            {blocks.map((entry, i) => (
                                <View
                                    key={entry.id ?? 'new-' + i}
                                    style={[s.panel, { backgroundColor: c.panel }]}
                                >
                                    <Row
                                        title={entry.name || 'New instruction'}
                                        tag={entry.enabled ? 'On' : 'Off'}
                                        active={open === i}
                                        press={() => expand(open === i ? undefined : i)}
                                    />
                                    {open === i &&
                                        (manage ? (
                                            <>
                                                <Input
                                                    label="Instruction name"
                                                    value={entry.name}
                                                    maxLength={original.nameLimit}
                                                    editable={!saving}
                                                    onChangeText={(name) => patch(i, { name })}
                                                />
                                                <Input
                                                    label="Shared instruction"
                                                    style={writing}
                                                    multiline
                                                    value={entry.text}
                                                    maxLength={original.textLimit}
                                                    editable={!saving}
                                                    onChangeText={(text) => patch(i, { text })}
                                                />
                                                <View style={s.row}>
                                                    <View style={s.fill}>
                                                        <T>Enabled</T>
                                                    </View>
                                                    <SettingSwitch
                                                        accessibilityLabel="Enabled"
                                                        value={entry.enabled}
                                                        onValueChange={(enabled) =>
                                                            patch(i, { enabled })
                                                        }
                                                    />
                                                </View>
                                                <View style={wrap}>
                                                    <Button
                                                        title="Move up"
                                                        disabled={i === 0}
                                                        press={() => move(i, -1)}
                                                    />
                                                    <Button
                                                        title="Move down"
                                                        disabled={i === blocks.length - 1}
                                                        press={() => move(i, 1)}
                                                    />
                                                    <Button title="Remove" press={() => remove(i)} />
                                                </View>
                                            </>
                                        ) : (
                                            <T select>{entry.text}</T>
                                        ))}
                                </View>
                            ))}
                            {manage && blocks.length < original.blockLimit && (
                                <Button
                                    title="Add instruction"
                                    press={() => {
                                        setBlocks([
                                            ...blocks,
                                            { id: null, name: '', text: '', enabled: true },
                                        ])
                                        expand(blocks.length)
                                    }}
                                />
                            )}
                        </>
                    )}
                    {voice && (
                        <Availability
                            voice={voice}
                            review={() => {
                                close()
                                connections()
                            }}
                        />
                    )}
                </ScrollView>
            </SafeAreaView>
        </Modal>
    )
}
function Availability({ voice, review }: { voice: Voice; review: () => void }) {
    const c = useTheme(),
        limits = voice.limits
    const slots = [voice.listen, voice.speak, voice.live, voice.cellular]
    const available = slots.some((slot) => slot?.selected || slot?.sources.length)
    const bytes = limits.maxRecordingBytes
    return (
        <>
            {available ? (
                <T kind="sub">
                    Current space settings. Recording and calls are unavailable in this build.
                </T>
            ) : (
                <>
                    <T kind="name">No voice models configured</T>
                    <T kind="sub">
                        This space needs a compatible connection for dictation, read aloud or calls.
                    </T>
                </>
            )}
            {available &&
                (
                    [
                        ['listen', 'Dictation'],
                        ['speak', 'Read aloud'],
                        ['live', 'Live calls'],
                        ['cellular', 'Phone calls'],
                    ] as const
                ).map(([key, title]) => {
                    const slot = voice[key]
                    if (!slot) return null
                    const value = slot.selected
                    return (
                        <View key={key} style={[s.panel, { backgroundColor: c.panel }]}>
                            <T kind="name">{title}</T>
                            {value ? (
                                <>
                                    <T one>
                                        {value.connectionName}
                                        {value.automatic ? ' (automatic)' : ''}
                                    </T>
                                    <T kind="mono" one>
                                        {value.model}
                                    </T>
                                    {!!value.voice && <T one>{value.voice}</T>}
                                </>
                            ) : (
                                <T kind="sub">
                                    {slot.sources.length
                                        ? 'No model selected'
                                        : 'No compatible model configured'}
                                </T>
                            )}
                        </View>
                    )
                })}
            {bytes != null && (
                <T>
                    Recording limit:{' '}
                    {bytes % 1048576 === 0
                        ? bytes / 1048576 + ' MiB'
                        : bytes.toLocaleString() + ' bytes'}
                </T>
            )}
            {limits.maxReadAloudCharacters != null && (
                <T>Read aloud limit: {limits.maxReadAloudCharacters.toLocaleString()} characters</T>
            )}
            {limits.maxCallMinutes != null && <T>Call limit: {limits.maxCallMinutes} minutes</T>}
            <Button title="Review connections" press={review} />
        </>
    )
}
