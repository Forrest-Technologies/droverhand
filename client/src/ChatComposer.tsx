import React, { useEffect, useImperativeHandle, useRef, useState } from 'react'
import { ActivityIndicator, AppState, FlatList, Image, Keyboard, Platform, View } from 'react-native'
import { pictureRefusalNeedsAdmin } from './attachmentBounds'
import { composerReturn, composerTransfers, revealComposerCaret } from './bridge'
import { createDraftSaver } from './chatDraft'
import { isTouchKeyboardPlatform, shouldDismissOnSend } from './chatScroll'
import { failure, type Bot, type Request, type StoredFile, type Thread } from './client'
import { composerListKeys } from './deviceSettings'
import { composerKeys } from './composerKeys'
import {
    choiceLabel,
    choices,
    choose,
    closeList,
    emptyDraft,
    moveCaret,
    sameMarks,
    selected,
    type Selection,
    putBack,
    replaceText,
    standing,
    typeText,
    type Choice,
    type Draft,
} from './composerReferences'
import { useReferenceInput } from './useReferenceInput'
import ComposerSkills, { skillListId, skillOptionId } from './ComposerSkills'
import ContextMeter, { type useContextMeter } from './ContextMeter'
import { placeCaret } from './placeCaret'
import { linux } from './hostPlatform'
import { ordered, recover } from './outbox'
import { canSend, decode, empty, encode, previewOf, type Attachment, type Parts } from './parts'
import type { BotSkill, BotSkills } from './skills'
import { RecordingBar, SpeechButton, type useChatSpeech } from './SpeechBar'
import { appendTranscript } from './speechControls'
import { layout, useTheme } from './theme'
import { actionName, alternative, lineGesture, sendGesture, type ChatPreferences } from './typing'
import { Button, Icon, Input, s, T } from './ui'

export type UnconfirmedSend = {
    text: string
    parts: Parts
    previous: Set<string>
    match?: boolean
}

export type AttachedDraft = { draft: Draft; parts: Parts; focusAfterPaste?: boolean }

// The same attachment object crosses the first-chat remount. Keep image bytes out of saved drafts.
const thumbnails = new WeakMap<Attachment, string>()

function PasteThumbnail({ uri }: { uri: string }) {
    return <Image source={{ uri }} accessible={false} resizeMode="contain"
        style={{ width: layout.target, height: layout.target, borderRadius: layout.control }} />
}

export type ComposerHandle = {
    focus: () => void
    blur: () => void
    replaceWith: (text: string) => void
    appendShared: (text: string, files: Attachment[]) => void
    setQuote: (quote: Parts['quote']) => void
    clearQuoteIfIn: (ids: string[]) => void
    flushDraft: () => void
}

/** Browsers add no line for Ctrl or Cmd + Enter. This way keeps the caret and undo, and reports the change. */
function startLine() {
    const page = globalThis as unknown as {
        document: { execCommand(name: string, dialog: boolean, value: string): boolean }
    }
    page.document.execCommand('insertText', false, '\n')
}

type Props = {
    ref?: React.Ref<ComposerHandle>
    thread: Thread
    bots: Bot[]
    setBots: (bots: Bot[]) => void
    startChat: () => Promise<Thread>
    discardEmpty: () => Promise<void>
    started: (thread: Thread, attachment: AttachedDraft) => void
    attachment?: AttachedDraft
    storageKey: string
    name: string
    width: number
    short: boolean
    inline: boolean
    maxHeight: number
    prefs: ChatPreferences
    request: Request
    ready: boolean
    run?: string
    hasActivity: boolean
    reconnecting: boolean
    loading: boolean
    sending: boolean
    paused: boolean
    botPaused: boolean
    workOpen: boolean
    modalOpen: boolean
    error: string
    unconfirmed?: UnconfirmedSend
    model: string
    showModel: boolean
    meter: ReturnType<typeof useContextMeter>
    memory?: { title: string; open: () => void }
    chooseImageReader?: () => void
    speech: ReturnType<typeof useChatSpeech>
    delivery?: import('./ShareReview').DraftDelivery
    findingOpen: boolean
    closeFind: () => void
    onDraftReady: () => void
    onDraftPresence: (present: boolean) => void
    onFileBusyChange: (busy: boolean) => void
    onDeliverResetOverlays: () => void
    onPreviewFile: (file: StoredFile) => void
    onOpenOptions: () => void
    onOpenSkill: (id?: string) => void
    onStopRun: () => void
    onNotice: (text: string) => void
    onDismissUnconfirmed: (clearDraft: boolean) => void
    onCheckUnconfirmed: () => void
    onSend: (
        sent: Draft,
        parts: Parts,
        busy: 'queue' | 'steer' | undefined,
        onSettled: (accepted: boolean) => { text: string; parts: Parts; marks: Draft['marks'] },
        onSaveResults: (draftOk: boolean, partsOk: boolean) => void,
    ) => Promise<void>
}

export default React.memo(function ChatComposer({
    ref,
    thread,
    bots,
    setBots,
    startChat,
    discardEmpty,
    started,
    attachment,
    storageKey,
    name,
    width,
    short,
    inline,
    maxHeight,
    prefs,
    request,
    ready,
    run,
    hasActivity,
    reconnecting,
    loading,
    sending,
    paused,
    botPaused,
    workOpen,
    modalOpen,
    error,
    unconfirmed,
    model,
    showModel,
    meter,
    memory,
    chooseImageReader,
    speech,
    delivery,
    findingOpen,
    closeFind,
    onDraftReady,
    onDraftPresence,
    onFileBusyChange,
    onDeliverResetOverlays,
    onPreviewFile,
    onOpenOptions,
    onOpenSkill,
    onStopRun,
    onNotice,
    onDismissUnconfirmed,
    onCheckUnconfirmed,
    onSend,
}: Props) {
    const c = useTheme()
    const desktop = c.desktop
    const id = thread.id
    const touchMobile = isTouchKeyboardPlatform(
        Platform.OS,
        Platform.OS === 'ios' ? Platform.isMacCatalyst : false,
    )

    const [editing, editFocus] = useState(false)
    const [written, setWritten] = useState<Draft>(emptyDraft)
    const draft = written.text
    const [parts, setParts] = useState<Parts>(empty)
    const [draftReady, setDraftReady] = useState(false)
    const [skills, setSkills] = useState<BotSkill[]>([])
    const [botsFailed, setBotsFailed] = useState(false)
    const [skillsFailed, setSkillsFailed] = useState(false)
    const [looking, setLooking] = useState(false)
    const lookup = useRef(0)
    const [pointed, point] = useState(0)
    const [fileBusy, setFileBusy] = useState(false)
    const [pasting, setPasting] = useState<{ uri?: string }>()
    // Only retain previews for this draft. Never serialize clipboard data into saved parts.
    const [fileError, fileProblem] = useState('')
    const [fileRefusal, setFileRefusal] = useState('')
    const [percent, progress] = useState<number>()
    const [savingFailed, setSavingFailed] = useState(false)
    const [partsFailed, setPartsFailed] = useState(false)
    const [outgoing, setOutgoing] = useState<string>()

    const live = useRef(true)
    const selectionRef = useRef<Selection | undefined>(undefined)
    const input = useRef<Draft>(emptyDraft)
    const partsRef = useRef<Parts>(empty)
    const caret = useRef<number | undefined>(undefined)
    const submitting = useRef(false)
    const attaching = useRef(false)
    const composer = useRef<React.ComponentRef<typeof Input>>(null)
    const prevPresent = useRef(false)

    function reportPresence(text: string, nextParts: Parts) {
        const present = !!(text || nextParts.files.length || nextParts.quote)
        if (present !== prevPresent.current) {
            prevPresent.current = present
            onDraftPresence(present)
        }
    }

    const saver = useRef<ReturnType<typeof createDraftSaver> | undefined>(undefined)
    if (!saver.current && id) {
        saver.current = createDraftSaver({
            after: (ms, fn) => {
                const timer = setTimeout(fn, ms)
                return () => clearTimeout(timer)
            },
            saveText: (text) => ordered(storageKey, () => request('saveDraft', { thread: id, text })),
            saveParts: (encoded) => ordered(storageKey, () => request('saveParts', { thread: id, text: encoded })),
            onTextResult: (ok) => {
                if (live.current) setSavingFailed(!ok)
            },
            onPartsResult: (ok) => {
                if (live.current) setPartsFailed(!ok)
            },
            textDelayMs: Platform.OS === 'web' ? 50 : 150,
        })
    }

    function show(next: Draft) {
        input.current = next
        setWritten(next)
        reportPresence(next.text, partsRef.current)
    }

    function keepParts(next: Parts) {
        const text = encode({ ...next, skills: input.current.marks })
        saver.current?.scheduleParts(text)
    }

    function saveParts(next: Parts) {
        partsRef.current = next
        setParts(next)
        reportPresence(input.current.text, next)
        keepParts(next)
    }

    function edit(next: Draft) {
        const { text, marks } = input.current
        show(next)
        if (submitting.current) return
        if (next.marks !== marks) keepParts(partsRef.current)
        if (next.text === text) return
        saver.current?.scheduleText(next.text)
    }

    // Load local draft & parts in parallel with Chat's network history fetch.
    useEffect(() => {
        live.current = true
        if (!id) {
            setDraftReady(true)
            onDraftReady()
            return () => { live.current = false }
        }
        if (attachment) {
            // The file already belongs to the new thread. The local draft is
            // a backup, so a write failure must not strand the file.
            show(attachment.draft)
            saveParts(attachment.parts)
            saver.current?.scheduleText(attachment.draft.text)
            saver.current?.flush()
            setDraftReady(true)
            onDraftReady()
        } else ordered(storageKey, () =>
            Promise.allSettled([
                request<string | null>('draft', { thread: id }),
                request<string | null>('parts', { thread: id }),
            ]),
        )
            .then(([v, raw]) => {
                if (!live.current) return
                if (v.status === 'fulfilled') show({ text: v.value || '', marks: [] })
                else setSavingFailed(true)
                if (raw.status === 'fulfilled') {
                    const { skills: marks, ...saved } = decode(raw.value)
                    partsRef.current = saved
                    setParts(saved)
                    reportPresence(input.current.text, saved)
                    if (marks) show({ ...input.current, marks: standing(input.current.text, marks) })
                } else setPartsFailed(true)
            })
            .catch(() => {
                if (live.current) setPartsFailed(true)
            })
            .finally(() => {
                if (live.current) {
                    setDraftReady(true)
                    onDraftReady()
                }
            })

        const bg = AppState.addEventListener('change', (state) => {
            if (state === 'background') saver.current?.flush()
        })
        const page = globalThis as {
            addEventListener?: (event: string, fn: () => void) => void
            removeEventListener?: (event: string, fn: () => void) => void
        }
        const onPageHide = () => saver.current?.flush()
        page.addEventListener?.('pagehide', onPageHide)
        return () => {
            live.current = false
            bg.remove()
            page.removeEventListener?.('pagehide', onPageHide)
            saver.current?.dispose()
        }
    }, [id])

    // The field moves its caret to the end when the text is not what the person typed.
    React.useLayoutEffect(() => {
        const at = caret.current
        if (at === undefined) return
        caret.current = undefined
        // iOS does not report a selection event when the app sets the caret.
        selectionRef.current = { start: at, end: at }
        placeCaret(composer.current, written.text, at)
    }, [written])

    useImperativeHandle(ref, () => ({
        focus: () => composer.current?.focus(),
        blur: () => composer.current?.blur(),
        replaceWith: (text: string) => {
            if (submitting.current) return
            edit(replaceText(input.current, text))
            if (!touchMobile) composer.current?.focus()
        },
        appendShared: (text: string, files: Attachment[]) => {
            if (text) edit(replaceText(input.current, recover(input.current.text, text)))
            if (files.length) saveParts({ ...partsRef.current, files: [...partsRef.current.files, ...files] })
        },
        setQuote: (quote: Parts['quote']) => {
            saveParts({ ...partsRef.current, quote })
        },
        clearQuoteIfIn: (ids: string[]) => {
            if (partsRef.current.quote && ids.includes(partsRef.current.quote.id)) {
                saveParts({ ...partsRef.current, quote: undefined })
            }
        },
        flushDraft: () => saver.current?.flush(),
    }))

    // A bot can be paused or removed while this chat stays open. Show one consistent list per @.
    async function loadChoices() {
        const current = ++lookup.current
        setLooking(true)
        const [crew, library] = await Promise.allSettled([
            request<Bot[]>('bots'),
            thread.isYours ? undefined : request<BotSkills>('botSkills', { bot: thread.botId }),
        ])
        if (!live.current || current !== lookup.current) return
        if (crew.status === 'fulfilled') setBots(crew.value)
        setBotsFailed(crew.status === 'rejected')
        if (library.status === 'fulfilled') setSkills(library.value?.skills ?? [])
        setSkillsFailed(library.status === 'rejected')
        setLooking(false)
    }

    const watchInput = useReferenceInput(composer, selectionRef, written, text => typed(text, false))

    function typed(text: string, composing: boolean) {
        const next = typeText(input.current, text, skills, composing, looking ? null : bots, selectionRef.current)
        selectionRef.current = undefined
        if (next.word && next.word.at !== input.current.word?.at) void loadChoices()
        caret.current = next.caret
        point(0)
        edit(next)
    }

    function pick(skill: Choice) {
        const next = choose(input.current, skill)
        caret.current = next.caret
        edit(next)
        composer.current?.focus()
    }

    async function attach(remove?: Attachment, ticket?: number) {
        if (attaching.current || fileBusy || sending) return
        if (!draftReady) {
            fileProblem('Wait until the chat is ready, then attach the file again.')
            setFileRefusal('')
            return
        }
        // A picture pasted on a phone keeps the keyboard up, so the person can go on typing while it uploads.
        const imagePaste = (Platform.OS === 'ios' || Platform.OS === 'android') && ticket !== undefined
        const keepFocus = imagePaste || (Platform.OS === 'ios' && !!remove)
        if (touchMobile && !keepFocus) Keyboard.dismiss()
        if (imagePaste) setPasting({})
        saver.current?.flush()
        let created: Thread | undefined
        attaching.current = true
        setFileBusy(true)
        onFileBusyChange(true)
        fileProblem('')
        setFileRefusal('')
        progress(undefined)
        try {
            if (remove) {
                await request('detach', { thread: id, file: remove.id })
                saveParts({
                    ...partsRef.current,
                    files: partsRef.current.files.filter((f) => f.id !== remove.id),
                })
            } else {
                const start = id ? undefined : async () => {
                    created = await startChat()
                    return created.id
                }
                let thumbnail: string | undefined
                const onThumbnail = (uri: string) => {
                    if (!live.current) return
                    thumbnail = uri
                    setPasting({ uri })
                }
                const file = await request<(Attachment & { problem?: string; refusal?: string }) | null>(
                    'attach',
                    {
                        thread: id, count: partsRef.current.files.length, ticket, start,
                        ...(imagePaste && { onThumbnail }),
                    },
                    (event) => {
                        if ('kind' in event && event.kind === 'upload' && event.total && event.sent)
                            progress(Math.floor((100 * event.sent) / event.total))
                    },
                )
                if (file?.problem) {
                    fileProblem(file.problem)
                    setFileRefusal(file.refusal ?? '')
                    if (created) {
                        try {
                            await discardEmpty()
                        } catch {
                            fileProblem(file.problem + ' Check your chats before trying again.')
                        }
                    }
                    return
                }
                if (file) {
                    if (thumbnail) thumbnails.set(file, thumbnail)
                    const next = { ...partsRef.current, files: [...partsRef.current.files, file] }
                    if (created && live.current) {
                        started(created, {
                            draft: input.current,
                            parts: next,
                            focusAfterPaste: imagePaste && composer.current?.isFocused(),
                        })
                    } else saveParts(next)
                }
            }
        } catch (e) {
            fileProblem(failure(e))
            setFileRefusal(refusalOf(e))
            if (created) {
                try {
                    await discardEmpty()
                } catch {
                    fileProblem(failure(e) + ' Check your chats before trying again.')
                }
            }
        } finally {
            attaching.current = false
            setPasting(undefined)
            setFileBusy(false)
            onFileBusyChange(false)
            progress(undefined)
        }
    }

    useEffect(() => {
        if (!delivery || delivery.thread !== id || !draftReady || fileBusy || sending) return
        if (savingFailed || partsFailed || speech.dictating) {
            delivery.fail('Check your current draft, then share again.')
            return
        }
        delivery.add(partsRef.current.files.length, (text, files) => {
            if (!live.current) throw new Error('The chat was closed.')
            onDeliverResetOverlays()
            if (text) edit(replaceText(input.current, recover(input.current.text, text)))
            if (files.length) saveParts({ ...partsRef.current, files: [...partsRef.current.files, ...files] })
        })
    }, [delivery, id, draftReady, fileBusy, sending])

    // React 19.2.x (Windows) can retain stale closures in React.useEffectEvent inside React.memo;
    // keep the latest handlers in refs so native transfer and hardware-return listeners always read fresh state.
    const transferRef = useRef<(ticket?: number, problem?: string) => void>(() => {})
    transferRef.current = (ticket?: number, problem?: string) => {
        if (problem) {
            fileProblem(problem)
            setFileRefusal('')
            return
        }
        if (
            !ready ||
            !draftReady ||
            attaching.current ||
            fileBusy ||
            sending ||
            run ||
            speech.dictating ||
            paused
        ) {
            fileProblem('Wait until the chat is ready, then attach the file again.')
            setFileRefusal('')
            return
        }
        if (ticket !== undefined) void attach(undefined, ticket)
    }

    useEffect(() => {
        if (modalOpen) return
        return composerTransfers((ticket, problem) => transferRef.current(ticket, problem), composer.current)
    }, [modalOpen, id])

    const preferred = prefs.busy
    const other = alternative(preferred)
    const enable =
        !workOpen &&
        !speech.dictating &&
        !botPaused &&
        !paused &&
        !unconfirmed &&
        !(error && (run || hasActivity)) &&
        !loading &&
        !reconnecting &&
        canSend(draft, parts) &&
        !sending &&
        !fileBusy &&
        ready &&
        draftReady

    async function submit(busy?: 'queue' | 'steer', fromHardwareKey = false) {
        const sent = closeList(input.current)
        if (!enable || attaching.current || submitting.current || sent.text !== draft) return
        if (shouldDismissOnSend(Platform.OS, Platform.OS === 'ios' ? Platform.isMacCatalyst : false, fromHardwareKey)) {
            composer.current?.blur()
            Keyboard.dismiss()
        }
        // Cancel queued keystroke timers so `send()` doesn't wait behind backlogged Keychain writes.
        saver.current?.cancelPending()
        fileProblem('')
        setFileRefusal('')
        setOutgoing(draft)
        submitting.current = true
        const currentParts = partsRef.current
        show(emptyDraft)
        // Send can't be pressed again yet, and Windows and Linux would move focus to another control.
        if (Platform.OS === 'windows' || linux) composer.current?.focus()
        try {
            await onSend(
                sent,
                currentParts,
                busy,
                (accepted) => {
                    submitting.current = false
                    if (!accepted) input.current = putBack(sent, input.current)
                    const finalParts = accepted ? empty : currentParts
                    if (live.current) {
                        setOutgoing(undefined)
                        setWritten(input.current)
                        if (accepted) {
                            partsRef.current = empty
                            setParts(empty)
                        }
                        reportPresence(input.current.text, finalParts)
                    }
                    return { text: input.current.text, parts: finalParts, marks: input.current.marks }
                },
                (draftOk, partsOk) => {
                    if (live.current) {
                        setSavingFailed(!draftOk)
                        setPartsFailed(!partsOk)
                    }
                },
            )
        } finally {
            submitting.current = false
            if (live.current) setOutgoing(undefined)
        }
    }

    const pending = !!written.word && looking
    const offered = pending ? [] : choices(written, skills, botsFailed ? [] : bots)
    const highlighted = Math.min(pointed, offered.length - 1)

    function steer(key: string) {
        if (pending && key !== 'Escape') return key === 'Enter' || key === 'Tab'
        const step = key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0
        if (step) point((highlighted + step + offered.length) % offered.length)
        else if (key === 'Enter' || key === 'Tab') pick(offered[highlighted])
        else if (key === 'Escape') show(closeList(input.current))
        else return false
        return true
    }

    const picking = editing && (pending || !!offered.length) && !modalOpen
    const listKey = useRef(steer)
    listKey.current = steer
    useEffect(() => {
        if (picking) return composerListKeys(key => {
            if (composer.current?.isFocused()) listKey.current(key)
        })
    }, [picking])

    const hardwareReturnRef = useRef<(text: string) => void>(() => {})
    hardwareReturnRef.current = (text: string) => {
        if (
            composer.current?.isFocused() &&
            prefs.shortcut !== 'Button' &&
            text === input.current.text &&
            text === draft &&
            enable &&
            !paused &&
            !modalOpen
        )
            void submit(run ? preferred : undefined, true)
    }

    useEffect(() => composerReturn((text) => hardwareReturnRef.current(text)), [])

    const { state: audio, controls, options: voices } = speech

    return (
        <>
            {unconfirmed?.match && !error ? (
                <View accessibilityRole="alert">
                    <T kind="sub" center>
                        A matching message appeared in the chat.
                    </T>
                    <View style={[s.row, s.center, { flexWrap: 'wrap' }]}>
                        <Button
                            title="Keep draft"
                            press={() => {
                                onDismissUnconfirmed(false)
                                if (!touchMobile) composer.current?.focus()
                            }}
                        />
                        {draft === unconfirmed.text && encode({ ...parts, skills: written.marks }) === encode(unconfirmed.parts) && (
                            <Button
                                title="Clear draft"
                                destructive
                                disabled={fileBusy}
                                press={() => {
                                    if (input.current.text !== unconfirmed.text || attaching.current ||
                                        !sameMarks(input.current.marks, unconfirmed.parts.skills)) return
                                    onDismissUnconfirmed(true)
                                    edit(emptyDraft)
                                    saveParts(empty)
                                    if (!touchMobile) composer.current?.focus()
                                }}
                            />
                        )}
                    </View>
                </View>
            ) : unconfirmed && !loading ? (
                <View accessibilityRole="alert">
                    <T kind="sub" center color={c.error}>
                        {error || 'Delivery is still unconfirmed.'}
                    </T>
                    <Button title="Check latest messages" press={onCheckUnconfirmed} />
                </View>
            ) : null}
            {!!fileError && (
                <View style={{ paddingHorizontal: 14 }}>
                    <View style={s.row}>
                        <View style={s.fill} accessibilityRole="alert">
                            <T kind="sub" color={c.error}>
                                {fileError}
                            </T>
                            {fileRefusal === 'model_cannot_read_images' && !chooseImageReader && (
                                <T kind="sub">{pictureRefusalNeedsAdmin}</T>
                            )}
                        </View>
                        <Button title="Dismiss file error" icon="×" press={() => {
                            fileProblem('')
                            setFileRefusal('')
                        }} />
                    </View>
                    {fileRefusal === 'model_cannot_read_images' && chooseImageReader && (
                        <Button title="Choose image reader" press={chooseImageReader} />
                    )}
                </View>
            )}
            {!pasting && percent !== undefined && (
                <T kind="sub" center>
                    {percent >= 100 ? 'Processing file…' : 'Uploading ' + percent + '%'}
                </T>
            )}
            {(savingFailed || partsFailed) && (
                <View accessibilityRole="alert">
                    <T kind="sub" color={c.error} center>
                        Check your draft and files. Changes may be lost if you leave.
                    </T>
                </View>
            )}
            {outgoing !== undefined && (
                <View accessibilityLiveRegion="polite" style={{ paddingHorizontal: s.bar.paddingHorizontal }}>
                    <T kind="sub" one center>
                        {outgoing ? 'Sending… ' + outgoing : 'Sending files…'}
                    </T>
                </View>
            )}
            <View
                style={{
                    borderRadius: layout.composer,
                    backgroundColor: c.card,
                    borderWidth: layout.line,
                    borderColor: editing ? c.edge : c.line,
                    marginHorizontal: desktop?.inset ?? (width >= layout.phone ? layout.gutter : layout.inset),
                    marginBottom: !short && width >= layout.phone ? layout.section : layout.inset,
                    padding: short ? layout.small : layout.gap,
                }}
            >
                {parts.quote && (
                    <View style={s.row}>
                        <View style={{ flex: 1, paddingLeft: 12 }}>
                            <T one kind="sub">
                                ↳ {parts.quote.text}
                            </T>
                        </View>
                        <Button
                            disabled={sending || fileBusy}
                            title="Remove quote"
                            icon="×"
                            press={() => saveParts({ ...partsRef.current, quote: undefined })}
                        />
                    </View>
                )}
                {pasting && (
                    <View style={[s.row, { paddingHorizontal: layout.inset, minHeight: layout.target }]}>
                        {pasting.uri ? <PasteThumbnail uri={pasting.uri} /> : <ActivityIndicator color={c.live} />}
                        <T kind="sub">{percent === 100 ? 'Processing image…' : percent === undefined
                            ? 'Adding image…' : 'Uploading ' + percent + '%'}</T>
                    </View>
                )}
                {!!parts.files.length && (
                    <FlatList
                        style={{ maxHeight: short ? 48 : 104 }}
                        keyboardShouldPersistTaps={Platform.OS === 'ios' ? 'handled' : undefined}
                        data={parts.files}
                        keyExtractor={(file) => file.id}
                        renderItem={({ item: file }) => {
                            const staged = previewOf(file)
                            const thumbnail = thumbnails.get(file)
                            const label = (
                                <>
                                    {thumbnail ? <PasteThumbnail uri={thumbnail} /> :
                                        <Icon name="File" color={staged ? c.live : c.sub} />}
                                    <View style={s.fill}>
                                        <T kind="sub" color={staged ? c.live : c.sub} one>
                                            {file.name}
                                        </T>
                                    </View>
                                </>
                            )
                            return (
                                <View style={s.row}>
                                    {staged ? (
                                        <Button
                                            title={'Preview ' + file.name}
                                            press={() => {
                                                if (touchMobile) Keyboard.dismiss()
                                                onPreviewFile(staged)
                                            }}
                                            disabled={sending || fileBusy}
                                            style={[s.row, s.fill]}
                                        >
                                            {label}
                                        </Button>
                                    ) : (
                                        <View style={[s.row, s.fill]}>{label}</View>
                                    )}
                                    <Button
                                        title={'Remove ' + file.name}
                                        icon="×"
                                        disabled={sending || fileBusy}
                                        press={() => void attach(file)}
                                    />
                                </View>
                            )
                        }}
                    />
                )}
                {/* GTK speaks changes to a mounted live region. Its announcement method does nothing. */}
                {linux && <View accessibilityLiveRegion="polite"
                    accessibilityLabel={offered[highlighted] ? choiceLabel(offered, highlighted) : ''}
                    style={{ position: 'absolute', width: layout.line, height: layout.line }} />}
                {/* Filtering changes row offsets. Measure a fresh list starting at the top. */}
                {!!offered.length && (
                    <ComposerSkills
                        key={offered.map(skillOptionId).join(',')}
                        choices={offered}
                        active={highlighted}
                        choose={pick}
                    />
                )}
                {pending && <T kind="sub">Loading choices…</T>}
                {!pending && botsFailed && written.word && (
                    <T kind="sub">Couldn’t load bots. Type @ to try again.</T>
                )}
                {!pending && skillsFailed && written.word && !skills.length && (
                    <T kind="sub">Couldn’t load this bot’s skills. Type @ to try again.</T>
                )}
                <View style={inline ? { flexDirection: 'row', alignItems: 'center', gap: 3 } : { gap: 3 }}>
                    <Input
                        ref={composer}
                        testID="chat-composer"
                        onLayout={() => {
                            if (editing) revealComposerCaret()
                        }}
                        {...(Platform.OS === 'web' && { numberOfLines: 1 })}
                        onFocus={() => { watchInput(); editFocus(true) }}
                        onBlur={() => {
                            editFocus(false)
                            saver.current?.flush()
                        }}
                        label={thread.isYours ? 'Message' : 'Message ' + name}
                        {...(thread.isYours && { placeholder: width < layout.phone
                            ? 'Message, or @ a bot' : 'Message, or type @ to bring in a bot' })}
                        autoFocus={!id || !!attachment?.focusAfterPaste}
                        multiline
                        {...composerKeys(
                            prefs.shortcut,
                            () => {
                                if (enable) void submit(run ? preferred : undefined, true)
                            },
                            () => {
                                if (partsRef.current.quote && !sending && !fileBusy)
                                    saveParts({ ...partsRef.current, quote: undefined })
                            },
                            pending || offered.length ? steer : undefined,
                        )}
                        onKeyPress={(event) => {
                            if (selectionRef.current)
                                selectionRef.current = { ...selectionRef.current, backspace: event.nativeEvent.key === 'Backspace' }
                            if (Platform.OS !== 'web') return
                            const press = event.nativeEvent as {
                                key: string
                                metaKey?: boolean
                                ctrlKey?: boolean
                                isComposing?: boolean
                                keyCode?: number
                                shiftKey?: boolean
                                altKey?: boolean
                                repeat?: boolean
                            }
                            if (
                                (pending || offered.length) &&
                                !press.isComposing &&
                                press.keyCode !== 229 &&
                                !press.metaKey &&
                                !press.ctrlKey &&
                                !press.altKey &&
                                !press.shiftKey &&
                                steer(press.key)
                            ) {
                                event.preventDefault()
                                return
                            }
                            if (
                                press.key === 'Escape' &&
                                !press.isComposing &&
                                partsRef.current.quote &&
                                !sending &&
                                !fileBusy
                            ) {
                                event.preventDefault()
                                saveParts({ ...partsRef.current, quote: undefined })
                                return
                            }
                            if (press.key === 'Escape' && !press.isComposing && findingOpen) {
                                event.preventDefault()
                                closeFind()
                                return
                            }
                            if (lineGesture(press, prefs.shortcut)) {
                                event.preventDefault()
                                startLine()
                                return
                            }
                            if (!sendGesture(press, prefs.shortcut)) return
                            event.preventDefault()
                            if (!press.repeat && enable) void submit(run ? preferred : undefined, true)
                        }}
                        style={[
                            {
                                borderWidth: 0,
                                maxHeight,
                                minHeight: layout.target,
                                paddingHorizontal: layout.gap,
                                paddingVertical: layout.small,
                                fontSize: layout.chat,
                                textAlignVertical: 'top',
                            },
                            desktop && { fontSize: desktop.reading, lineHeight: desktop.leading },
                            short && { paddingVertical: 5 },
                            inline && { flex: 1 },
                        ]}
                        editable={draftReady && (!!id || !(sending || (fileBusy && !pasting)))}
                        value={draft}
                        onChange={({ nativeEvent }) =>
                            typed(
                                nativeEvent.text,
                                !!(nativeEvent as { isComposing?: boolean }).isComposing,
                            )
                        }
                        onSelectionChange={({ nativeEvent: { selection } }) => {
                            selectionRef.current = selected(selectionRef.current, selection)
                            const next = moveCaret(input.current, selection.start, selection.end)
                            if (next !== input.current) show(next)
                        }}
                        {...(Platform.OS === 'web'
                            ? {
                                  'aria-autocomplete': 'list' as const,
                                  'aria-controls': offered.length ? skillListId : undefined,
                                  'aria-activedescendant':
                                      offered[highlighted] && skillOptionId(offered[highlighted]),
                              }
                            : {})}
                    />
                    <View style={[s.row, { gap: 4 }]}>
                        {speech.dictating ? (
                            <RecordingBar {...speech} />
                        ) : run ? (
                            <>
                                <Button
                                    title="Stop"
                                    disabled={sending || reconnecting}
                                    press={onStopRun}
                                />
                                {!inline && <View style={s.fill} />}
                                {canSend(draft, parts) && (
                                    <>
                                        <Button
                                            title={actionName[other]}
                                            disabled={!enable}
                                            press={() => void submit(other, false)}
                                        />
                                        <Button
                                            title={actionName[preferred]}
                                            primary
                                            disabled={!enable}
                                            press={() => void submit(preferred, false)}
                                            hold={() => void submit(other, false)}
                                        />
                                    </>
                                )}
                            </>
                        ) : (
                            <>
                                <Button
                                    title="Attach file"
                                    disabled={!ready || !draftReady || sending || fileBusy}
                                    press={() => void attach()}
                                >
                                    {fileBusy && !pasting ? (
                                        <ActivityIndicator color={c.live} />
                                    ) : (
                                        <Icon name="Plus" color={c.sub} />
                                    )}
                                </Button>
                                {!id && !model ? null : showModel ? (
                                    <Button
                                        title={(id ? 'Chat settings, model ' : 'Choose model, ') + model}
                                        disabled={!id && (sending || fileBusy)}
                                        press={() => {
                                            if (touchMobile) Keyboard.dismiss()
                                            onOpenOptions()
                                        }}
                                        style={[s.row, { flexShrink: 1, paddingHorizontal: layout.small }]}
                                    >
                                        <View style={{ flexShrink: 1 }}>
                                            <T one kind="sub">
                                                {model}
                                            </T>
                                        </View>
                                        <View style={{ transform: [{ rotate: '90deg' }] }}>
                                            <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                                        </View>
                                    </Button>
                                ) : (
                                    <Button
                                        title={id ? 'Chat settings' : 'Choose model, ' + model}
                                        disabled={!id && (sending || fileBusy)}
                                        press={() => {
                                            if (touchMobile) Keyboard.dismiss()
                                            onOpenOptions()
                                        }}
                                    >
                                        <Icon name="Controls" size={s.sub.lineHeight} color={c.sub} />
                                    </Button>
                                )}
                                {!thread.isYours && width < layout.phone && !inline && (
                                    <Button
                                        title="Skills"
                                        press={() => {
                                            if (touchMobile) Keyboard.dismiss()
                                            onOpenSkill()
                                        }}
                                        style={{ paddingHorizontal: layout.small }}
                                    />
                                )}
                                <ContextMeter meter={meter} main={thread.isMain} memory={memory} />
                                {!inline && <View style={s.fill} />}
                                {voices?.listen.selected && (
                                    <SpeechButton
                                        title="Record a message"
                                        disabled={
                                            !ready ||
                                            !draftReady ||
                                            sending ||
                                            fileBusy ||
                                            paused ||
                                            audio.phase === 'call'
                                        }
                                        press={() => {
                                            if (touchMobile) Keyboard.dismiss()
                                            controls?.dictate(
                                                request,
                                                voices.limits,
                                                (text, timedOut) => {
                                                    edit(
                                                        replaceText(
                                                            input.current,
                                                            appendTranscript(input.current.text, text),
                                                        ),
                                                    )
                                                    if (timedOut)
                                                        onNotice(
                                                            'Recording reached the time limit. Review the draft before sending.',
                                                        )
                                                    if (!touchMobile) composer.current?.focus()
                                                },
                                            )
                                        }}
                                    >
                                        <Icon name="Microphone" color={c.ink} />
                                    </SpeechButton>
                                )}
                                <Button
                                    title="Send"
                                    icon="↑"
                                    monochrome
                                    primary
                                    disabled={!enable}
                                    press={() => void submit(undefined, false)}
                                    style={{ borderRadius: layout.target, paddingHorizontal: layout.gap }}
                                />
                            </>
                        )}
                    </View>
                </View>
            </View>
        </>
    )
})

function refusalOf(error: unknown): string {
    if (!error || typeof error !== 'object' || !('refusal' in error)) return ''
    return typeof error.refusal === 'string' ? error.refusal : ''
}
