import { Pending } from './Feedback'
import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useState, useEffect } from 'react'
import { Keyboard, SafeAreaView, ScrollView, View } from 'react-native'
import { failure, type Request } from './client'
import { confirm } from './confirm'
import { changes, moveBlock, type Block, type Rules } from './instructions'
import { initial, editable, type Choice, type Policy } from './approvals'
import SpaceVoice from './SpaceVoice'
import Notifications from './Notifications'
import { AboutYouSettings } from './AboutYou'
import BotDefaultsSettings from './BotDefaultsSettings'
import ChatsModelSetting from './ChatsModelSetting'
import SpaceRules from './SpaceRules'
import { useTheme } from './theme'
import { SettingSwitch, Button, Input, Problem, Row, T, s } from './ui'
type Personal = { style: string; presets: { name: string; text: string }[]; limit: number }
type Shared = { shared: Rules; blockLimit: number; nameLimit: number; textLimit: number; limit: number }
type Props = { request: Request; manage: boolean; space: string; connections: () => void }
const labels = {
    approvals: 'Approvals',
    replyStyle: 'My reply style',
    instructions: 'Shared instructions',
    voiceOptions: 'Voice',
}
type Panel = keyof typeof labels
const wrap = { flexDirection: 'row', flexWrap: 'wrap', gap: 6 } as const

export function PersonalPreferences({ request, space, crew, locate }: {
    locate: (origin: import('./records').Origin) => void
    request: Request
    space: string
    crew?: () => void
}) {
    const { choose } = useSettings()
    return (
        <>
            <Row title={labels.replyStyle} detail="Your account across all spaces" press={() => choose('replyStyle')} />
            <AboutYouSettings locate={locate} request={request} space={space} />
            <Notifications request={request} crew={crew} />
        </>
    )
}

export function SpacePreferences({ request, manage, space }: Omit<Props, 'connections'>) {
    const { choose } = useSettings()
    return (
        <>
            <BotDefaultsSettings {...{ request, manage, space }} />
            <ChatsModelSetting {...{ request, manage, space }} />
            <Row title={labels.instructions} detail="Instructions for all bots" press={() => choose('instructions')} />
            {manage && <SpaceRules {...{ request, space }} />}
            <Row title={labels.approvals} detail="When tools need permission" press={() => choose('approvals')} />
            <Row title={labels.voiceOptions} detail="Dictation, read aloud, calls and avatars"
                press={() => choose('voiceOptions')} />
        </>
    )
}

export function PreferenceEditor(props: Props) {
    const { panel, choose } = useSettings()
    if (!panel || !(panel in labels)) return null
    return <Editor {...props} panel={panel as Panel} close={() => choose()} />
}

export function Editor(props: Props & { panel: Panel; close: () => void }) {
    if (props.panel === 'voiceOptions') return <SpaceVoice {...props} />
    return <SettingsEditor {...props} />
}
function SettingsEditor({
    panel,
    request,
    manage,
    space,
    close,
}: Props & { panel: Panel; close: () => void }) {
    const c = useTheme()
    const writing = { minHeight: c.settings?.description ?? 120, textAlignVertical: 'top' } as const
    const [error, problem] = useState(''),
        [retry, refresh] = useState(0),
        [saving, busy] = useState(false)
    const [policy, setPolicy] = useState<Policy>(),
        [choice, choose] = useState<Choice>()
    const [personal, setPersonal] = useState<Personal>()
    const [original, loaded] = useState<Shared>(),
        [style, setStyle] = useState('')
    const [blocks, setBlocks] = useState<Block[]>([]),
        [open, expand] = useState<number>()
    useEffect(() => {
        let active = true
        problem('')
        request<Personal | Shared | Policy>(panel)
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
                }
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
        confirm({ title: 'Discard changes?', keep: 'Keep editing', action: 'Discard' }, close)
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
        confirm({
            title: 'Remove this instruction?',
            detail: 'Saving will remove it for everyone in this space.',
            keep: 'Cancel',
            action: 'Remove',
        }, drop)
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
    const waiting = !personal && !original && !policy
    return (
        <ScreenModal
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
                        <Pending>Loading settings…</Pending>
                    )
                )}
                <ScrollView
                    contentContainerStyle={[s.page, c.settings?.page]}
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
                                                    style={[writing, c.settings && { minHeight: c.settings.instructions }]}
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
                </ScrollView>
            </SafeAreaView>
        </ScreenModal>
    )
}
