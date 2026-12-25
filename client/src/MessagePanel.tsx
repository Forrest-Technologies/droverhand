import { typeText, references, sameMarks, selected, type Draft, type Selection } from './composerReferences'
import { placeCaret } from './placeCaret'
import { useReferenceInput } from './useReferenceInput'
import { Inspector, WhenDrawn } from './ScreenNavigation'
import { TimestampLabel } from './TimestampLabel'
import { focusControl, FocusTarget, Pending } from './Feedback'
import React, { useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { failure, type Message, type Thread, type Request, type Reaction } from './client'
import Copy from './Copy'
import { canCopy, actions, reactions, type Removed } from './messageActions'
import { Button, Input, Problem, Row, T, s } from './ui'
import { RunDetail } from './Runs'
import { useTheme } from './theme'

type Props = {
    removed: (result: Removed) => void
    forked: (thread: Thread) => void
    message: Message
    messages: Message[]
    thread: string
    run?: string
    request: Request
    close: () => void
    replace: (item: Message) => void
    changed: (newRun?: string) => void
}
type Mode = 'remove' | 'rewrite' | 'resend' | 'regenerate'
export default function MessagePanel({
    message: m,
    messages,
    removed,
    forked,
    thread,
    run,
    request,
    close,
    replace,
    changed,
}: Props) {
    const c = useTheme(),
        [inspect, open] = useState(false)
    const [mode, setMode] = useState<Mode>()
    const [draft, setDraft] = useState<Draft & { caret?: number }>({ text: m.text, marks: m.skills ?? [] })
    const selection = React.useRef<Selection | undefined>(undefined)
    const { text, marks } = draft
    const field = React.useRef<React.ComponentRef<typeof Input>>(null)
    React.useLayoutEffect(() => {
        if (draft.caret === undefined) return
        selection.current = { start: draft.caret, end: draft.caret }
        placeCaret(field.current, draft.text, draft.caret)
    }, [draft])
    function revise(value: string) {
        const range = selection.current
        setDraft(previous => typeText(previous, value, [], false, [], range))
        selection.current = undefined
    }
    const watchInput = useReferenceInput(field, selection, draft, revise)
    const [error, setError] = useState(''),
        [busy, setBusy] = useState(false)
    const back = React.useRef<React.ComponentRef<typeof View>>(null)
    function focusBack() {
        if (!inspect && !mode) focusControl(back.current)
    }
    const available = actions(m, messages, run)
    const title = m.pending ? 'Remove from queue' : m.role === 'user' ? 'Delete message' : 'Delete reply'
    const updating = mode === 'rewrite'
    async function act(
        action: Mode | 'fork' | 'showVersion' | 'steerQueued' | 'react',
        target?: string,
    ) {
        if (busy) return
        setBusy(true)
        setError('')
        const base = { thread, message: m.id }
        const words = { ...base, text, ...(m.skills && { references: references(marks) }) }
        try {
            if (action === 'remove') {
                removed(await request<Removed>('removeTurn', base))
            } else if (action === 'fork') {
                forked(await request<Thread>('fork', base))
            } else if (action === 'react') {
                const reactions = await request<Reaction[]>(action, {
                    ...base,
                    reaction: target,
                    remove: !!m.reactions?.find((item) => item.key === target)?.mine,
                })
                replace({ ...m, reactions })
            } else if (action === 'rewrite' || action === 'steerQueued') {
                replace(await request<Message>(action, { ...words, run, was: m.text }))
            } else if (action === 'showVersion') {
                await request(action, { thread, message: target })
                changed()
            } else {
                const id = await request<string>(action, words)
                changed(id)
            }
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    function leave() {
        if (busy) return
        if (inspect) open(false)
        else if (mode) setMode(undefined)
        else close()
    }
    const panel = inspect && m.runId ? (
        <RunDetail id={m.runId} request={request} close={leave} retried={changed} />
    ) : (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button
                    ref={back}
                    title={mode ? 'Back to message' : 'Close message'}
                    icon="‹"
                    disabled={busy}
                    press={() => { setError(''); leave() }}
                />
                <View style={s.fill}>
                    <T kind="name">
                        {mode === 'remove'
                            ? title
                            : mode === 'regenerate'
                              ? 'Another reply'
                              : mode
                                ? 'Edit message'
                                : 'Message'}
                    </T>
                </View>

            </View>
            {busy && <Pending focus>{mode === 'remove' ? 'Removing message…' :
                mode === 'regenerate' || mode === 'resend' ? 'Starting run…' : 'Updating conversation…'}</Pending>}
            <ScrollView
                keyboardShouldPersistTaps="handled"
                contentContainerStyle={{
                    padding: 16,
                    gap: 10,
                    width: '100%',
                    maxWidth: 640,
                    alignSelf: 'center',
                }}
            >
                {!!error && <FocusTarget label={error}><Problem text={error} /></FocusTarget>}
                {mode === 'remove' ? (
                    <>
                        <T>
                            {m.pending
                                ? 'This removes the queued message immediately. You can’t undo this.'
                                : m.role === 'user'
                                  ? 'Delete this message from the conversation? You can undo it briefly before the conversation changes.'
                                  : 'Delete the reply and its run messages? You can undo it briefly before the conversation changes.'}
                        </T>
                        {!available.remove && (
                            <T color={c.error}>This message cannot be removed right now.</T>
                        )}
                        <Button
                            title={title}
                            disabled={busy || !available.remove}
                            primary destructive mark="Trash"
                            press={() => act('remove')}
                        />
                        {!!m.text && <T select>{m.text}</T>}
                        {m.files.map((f) => (
                            <T one key={f.id} kind="sub">
                                {f.name}
                            </T>
                        ))}
                    </>
                ) : mode ? (
                    <>
                        {mode !== 'regenerate' && (
                            <Input
                                label="Message text"
                                multiline
                                autoFocus
                                value={text}
                                onKeyPress={event => {
                                    if (selection.current)
                                        selection.current = { ...selection.current, backspace: event.nativeEvent.key === 'Backspace' }
                                }}
                                onSelectionChange={event => {
                                    selection.current = selected(selection.current, event.nativeEvent.selection)
                                }}
                                ref={field}
                                onFocus={watchInput}
                                onChangeText={revise}
                                style={{ minHeight: 110, maxHeight: 210, textAlignVertical: 'top' }}
                            />
                        )}
                        <T kind="sub">
                            {updating
                                ? m.pending
                                    ? 'Update the queued message before it runs.'
                                    : 'This replaces the reply in place. The original wording won’t be kept.'
                                : 'This starts a new run. The current conversation from this point stays available as an earlier version.'}
                        </T>
                        {!available[mode] && (
                            <T color={c.error}>
                                This action is no longer available. Reopen the message.
                            </T>
                        )}
                        <Button
                            title={
                                updating
                                    ? 'Save changes'
                                    : mode === 'regenerate'
                                      ? 'Generate another reply'
                                      : 'Send new version'
                            }
                            primary
                            disabled={
                                busy ||
                                !available[mode] ||
                                (mode !== 'regenerate' && (!text.trim() || (text === m.text && sameMarks(m.skills, marks))))
                            }
                            press={() => act(mode)}
                        />
                        {mode === 'regenerate' && <T select>{m.text}</T>}
                    </>
                ) : (
                    <>
                        <TimestampLabel at={m.createdAt} />
                        {!!m.model && (
                            <T kind="sub" one>
                                {m.model}
                            </T>
                        )}
                        {canCopy(m) && <Copy key={m.id} text={m.text} disabled={busy} />}
                        {available.react && (
                            <View
                                style={[
                                    s.row,
                                    { flexWrap: 'wrap', justifyContent: 'space-between', gap: 0 },
                                ]}
                            >
                                {reactions.map(([key, name, icon]) => {
                                    const current = m.reactions?.find((v) => v.key === key)
                                    return (
                                        <Button
                                            key={key}
                                            active={!!current?.mine}
                                            disabled={busy}
                                            title={current?.mine ? 'Remove ' + name + ' reaction' : name}
                                            press={() => act('react', key)}
                                            style={{ paddingHorizontal: 4 }}
                                        >
                                            <T>
                                                {icon}
                                                {current?.count ? ' ' + current.count : ''}
                                            </T>
                                        </Button>
                                    )
                                })}
                            </View>
                        )}
                        {!!m.runId && (
                            <Row
                                title="Run details"
                                detail="Status, tokens and tool activity"
                                press={busy ? undefined : () => open(true)}
                            />
                        )}
                        {available.steer && (
                            <Row
                                title="Steer with this message"
                                detail="Join the current run at its next step"
                                press={busy ? undefined : () => act('steerQueued')}
                            />
                        )}
                        {available.resend && (
                            <Row
                                title="Edit and resend"
                                detail="Keep this version and start a new run"
                                press={busy ? undefined : () => setMode('resend')}
                            />
                        )}
                        {available.fork && (
                            <Row
                                title="Branch from here"
                                detail="Copy through this message to a private chat"
                                press={busy ? undefined : () => act('fork')}
                            />
                        )}
                        {available.regenerate && (
                            <Row
                                title="Ask for another reply"
                                detail="Keep this reply as an earlier version"
                                press={busy ? undefined : () => setMode('regenerate')}
                            />
                        )}
                        {available.rewrite && (
                            <Row
                                title={m.pending ? 'Edit queued message' : 'Edit reply in place'}
                                press={busy ? undefined : () => setMode('rewrite')}
                            />
                        )}
                        {available.remove && (
                            <Button
                                title={title}
                                disabled={busy}
                                style={{ alignSelf: 'flex-start' }}
                                destructive mark="Trash"
                                press={() => setMode('remove')}
                            />
                        )}
                        {!!m.versions && m.versions.length > 1 && available.number > 0 && (
                            <View style={[s.row, { justifyContent: 'space-between', flexWrap: 'wrap' }]}>
                                <Button
                                    title="Previous version"
                                    icon="‹"
                                    disabled={busy || !available.previous}
                                    press={() => act('showVersion', available.previous)}
                                />
                                <T kind="name">
                                    Version {available.number} of {m.versions.length}
                                </T>
                                <Button
                                    title="Next version"
                                    icon="›"
                                    disabled={busy || !available.next}
                                    press={() => act('showVersion', available.next)}
                                />
                            </View>
                        )}
                        {!!m.text && <T select>{m.text}</T>}
                    </>
                )}
            </ScrollView>
        </View>
    )
    return (
        <Inspector visible onRequestClose={leave} supportedOrientations={['portrait', 'landscape']}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                {panel}
                <WhenDrawn run={focusBack} after={[mode, inspect]} />
            </SafeAreaView>
        </Inspector>
    )
}
