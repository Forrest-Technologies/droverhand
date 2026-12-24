import React, { useRef, useState } from 'react'
import { FlatList, Platform, Pressable, SafeAreaView, ScrollView, View } from 'react-native'
import { useDraftExit } from './AutomationControls'
import { failure, type Bot, type Request } from './client'
import { useOptions } from './EditorChoices'
import { FocusTarget, Pending } from './Feedback'
import { Select } from './KnowledgePieces'
import {
    afterSaving,
    candidatesOf,
    canChoose,
    choose,
    chooseAll,
    chosenLine,
    charactersOf,
    rewrite,
    savedLine,
    tooLong,
    type Candidate,
} from './noteImport'
import { Spoken } from './NoteRow'
import type { Memory } from './records'
import { ScreenModal } from './ScreenNavigation'
import { everyBot, type Kept, type NotesText, type Proposal, type SharedMemory } from './sharedMemory'
import { cardLayout, layout, useTheme } from './theme'
import { Button, Input, Problem, T, s } from './ui'
import type { Guard } from './useEditorExit'

type Props = {
    request: Request
    /** Where the person opened this from: every bot, or one bot's notes. */
    from: string
    bot?: Pick<Bot, 'id' | 'name'>
    close: () => void
    saved: (words: string) => void
}

const forEveryBot = 'For every bot'

/** How many characters of notes still fit where these are kept. */
async function roomFor(request: Request, target: string): Promise<number> {
    if (target === everyBot) {
        const { limit, used } = await request<SharedMemory>('aboutYou')
        return Math.max(0, limit - used)
    }
    const { notes, allowance = 0 } = await request<Memory>('memory', { bot: target })
    return Math.max(0, allowance - notes.reduce((sum, note) => sum + note.text.length, 0))
}

export default function ImportNotes({ request, from, bot, close, saved }: Props) {
    const c = useTheme()
    const [target, aim] = useState({ id: from, name: from === everyBot || !bot ? forEveryBot : 'For ' + bot.name })
    const [text, write] = useState('')
    const [review, show] = useState<{ rows: Candidate[]; limit?: number; room: number }>()
    const [editing, edit] = useState<number>()
    const [working, work] = useState('')
    const [problem, report] = useState('')
    const [receipt, tell] = useState('')
    const pending = useRef(false)
    const guard: Guard = useRef(null)
    const { close: leave, prompt } = useDraftExit({ guard, busy: !!working, cancel: close },
        !!text.trim() || !!review?.rows.length)

    async function run(progress: string, task: () => Promise<void>) {
        if (pending.current) return
        pending.current = true
        work(progress)
        report('')
        tell('')
        try {
            await task()
        } catch (error) {
            report(failure(error))
        } finally {
            pending.current = false
            work('')
        }
    }
    async function propose(source: NotesText) {
        const [proposal, room] = await Promise.all([
            request<Proposal>('proposeNotes', { target: target.id, ...source }), roomFor(request, target.id),
        ])
        show({ rows: candidatesOf(proposal), limit: proposal.limit, room })
    }
    function open() {
        void run('Choosing a file.', async () => {
            const file = await request<NotesText | null>('chooseNotesFile')
            if (!file) return
            write(file.text)
            work('Reading the text.')
            await propose(file)
        })
    }
    function save() {
        if (!review) return
        const texts = review.rows.filter(row => row.chosen).map(row => row.text)
        if (texts.length) void run('Saving your notes.', async () => {
            const kept = await request<Kept>('keepNotes', { target: target.id, texts })
            const words = savedLine(kept)
            const rows = afterSaving(review.rows, kept)
            show({ ...review, rows })
            edit(undefined)
            if (kept.saved.length) saved(words)
            if (!kept.refused.length) return close()
            tell(words)
            show({ ...review, rows, room: await roomFor(request, target.id) })
        })
    }

    const busy = !!working
    const status = <>
        {busy && <Pending>{working}</Pending>}
        {!!problem && <Problem text={problem} />}
    </>
    return (
        <ScreenModal visible accessibilityLabel="Bring notes in" presentationStyle="pageSheet"
            supportedOrientations={['portrait', 'landscape']} onRequestClose={leave}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    {review
                        ? <Button title="Back to the text" icon="‹" disabled={busy} press={() => {
                            show(undefined)
                            edit(undefined)
                            report('')
                            tell('')
                        }} />
                        : <Button title="Close" icon="×" disabled={busy} press={leave} />}
                    <View style={s.fill}>
                        <T kind="name">Bring notes in</T>
                        {review && <T kind="sub" one>{target.name}</T>}
                    </View>
                </View>
                {prompt}
                {review ? (
                    <Checklist {...{ review, busy, editing, edit, save, status, receipt }}
                        change={rows => show({ ...review, rows })} />
                ) : (
                    <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
                        <T>Paste a text or choose a file. Nothing is kept until you tick it.</T>
                        <Input label="Text to bring in" multiline value={text} onChangeText={write} editable={!busy}
                            style={{ minHeight: layout.target * 4, maxHeight: layout.target * 8, textAlignVertical: 'top' }} />
                        <Button title="Choose a file" disabled={busy} press={open} style={s.listAction} />
                        <Target {...{ request, target, aim }} disabled={busy} />
                        {status}
                        <Button title="Review notes" primary disabled={busy || !text.trim()} style={s.listAction}
                            press={() => run('Reading the text.', () => propose({ text, markdown: false }))} />
                    </ScrollView>
                )}
            </SafeAreaView>
        </ScreenModal>
    )
}

/** Whose notes these become. */
function Target({ request, target, aim, disabled }: {
    request: Request
    target: { id: string; name: string }
    aim: (target: { id: string; name: string }) => void
    disabled: boolean
}) {
    const bots = useOptions<Bot[]>(request, 'bots', {})
    const rows = [{ id: everyBot, name: forEveryBot }, ...(bots.data ?? []).map(({ id, name }) => ({ id, name: 'For ' + name }))]
    // The bot this was opened from is there before the others are read.
    const choices = rows.some(row => row.id === target.id) ? rows : [...rows, target]
    return (
        <View style={s.group}>
            <T kind="name">Keep them</T>
            <Select title="Keep them" value={target.id} choices={choices} disabled={disabled}
                choose={id => aim(choices.find(row => row.id === id) ?? target)} />
            {bots.notice}
        </View>
    )
}

function Checklist({ review, busy, editing, edit, save, change, status, receipt }: {
    review: { rows: Candidate[]; limit?: number; room: number }
    busy: boolean
    editing?: number
    edit: (id?: number) => void
    save: () => void
    change: (rows: Candidate[]) => void
    status: React.ReactNode
    receipt: string
}) {
    const c = useTheme()
    const { rows, limit, room } = review
    const chosen = rows.filter(row => row.chosen).length
    const over = charactersOf(rows) > room
    const line = chosenLine(rows, room)
    if (!rows.length) return (
        <View style={s.page}>
            <FocusTarget label="Nothing to keep"><T>Nothing in this text can be kept as a note.</T></FocusTarget>
        </View>
    )
    return (
        <>
            <FlatList
                style={s.fill}
                data={rows}
                keyExtractor={row => String(row.id)}
                keyboardShouldPersistTaps="handled"
                contentContainerStyle={s.page}
                extraData={editing}
                ListHeaderComponent={
                    <View style={s.group}>
                        {!!receipt && <FocusTarget label={receipt}><T kind="name">{receipt}</T></FocusTarget>}
                        <T>Tick what to keep. Press a line to change it first.</T>
                        <View style={[s.row, { flexWrap: 'wrap' }]}>
                            <Button title="Select all" disabled={busy} press={() => change(chooseAll(rows, true, limit))} />
                            <Button title="Clear" disabled={busy || !chosen}
                                press={() => change(chooseAll(rows, false, limit))} />
                        </View>
                    </View>
                }
                renderItem={({ item }) => (
                    <CandidateRow row={item} limit={limit} busy={busy} editing={editing === item.id}
                        tick={on => change(choose(rows, item.id, on, limit))}
                        open={() => edit(item.id)}
                        done={text => {
                            change(rewrite(rows, item.id, text, limit))
                            edit(undefined)
                        }} />
                )}
            />
            <View style={{ borderTopWidth: layout.line, borderColor: c.line }}>
                <View style={[s.page, { paddingVertical: layout.inset, gap: layout.gap }]}>
                    {status}
                    <Spoken words={line} />
                    {over && <T kind="sub">What does not fit is not saved and stays in this list.</T>}
                    <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between' }]}>
                        <View style={{ flexShrink: 1 }}><T color={over ? c.error : undefined}>{line}</T></View>
                        <Button title="Save notes" primary disabled={busy || !chosen || editing !== undefined} press={save} />
                    </View>
                </View>
            </View>
        </>
    )
}

function CandidateRow({ row, limit, busy, editing, tick, open, done }: {
    row: Candidate
    limit?: number
    busy: boolean
    editing: boolean
    tick: (on: boolean) => void
    open: () => void
    done: (text: string) => void
}) {
    const c = useTheme()
    const [text, write] = useState(row.text)
    const long = tooLong(editing ? { ...row, text, fits: undefined } : row, limit)
    const problem = long || row.reason
    if (editing) return (
        <View style={s.group}>
            <Input label="Note" multiline autoFocus value={text} onChangeText={write}
                style={{ minHeight: layout.target * 2, maxHeight: layout.target * 6, textAlignVertical: 'top' }} />
            {!!long && <T kind="sub" color={c.error}>{long}</T>}
            <Button title="Done" disabled={!text.trim()} style={s.listAction} press={() => done(text)} />
        </View>
    )
    const off = busy || (!row.chosen && !canChoose(row, limit))
    return (
        <View style={[s.row, { alignItems: 'flex-start', borderBottomWidth: layout.line, borderColor: c.line }]}>
            <Tick on={row.chosen} label={row.text} disabled={off} press={() => tick(!row.chosen)} />
            <View style={s.fill}>
                <Button title={'Change ' + row.text} disabled={busy} press={() => { write(row.text); open() }}
                    style={{ alignItems: 'flex-start', paddingHorizontal: layout.small, paddingVertical: layout.gap }}>
                    <T>{row.text}</T>
                </Button>
                {!!problem && (
                    <View style={{ paddingHorizontal: layout.small, paddingBottom: layout.gap }}>
                        <T kind="sub" color={c.error}>{problem}</T>
                    </View>
                )}
            </View>
        </View>
    )
}

function Tick({ on, label, disabled, press }: { on: boolean; label: string; disabled: boolean; press: () => void }) {
    const c = useTheme()
    return (
        <Pressable accessibilityRole="checkbox" accessibilityLabel={label} disabled={disabled}
            {...(Platform.OS === 'web' ? { 'aria-checked': on } : { accessibilityState: { checked: on, disabled } })}
            onPress={press}
            onKeyDown={event => {
                // Pressable takes Enter, and Space only for a button.
                if (event.nativeEvent.key !== ' ' || disabled) return
                event.preventDefault()
                press()
            }}
            style={[s.center, { width: layout.target, height: layout.target, outlineColor: c.sub }]}>
            <View style={[s.center, { width: layout.icon, height: layout.icon, borderRadius: cardLayout.radius,
                borderWidth: cardLayout.focus, borderColor: on ? c.intent : c.edge }, disabled && s.muted]}>
                {on && <View style={{ width: layout.gap, height: layout.gap, backgroundColor: c.intent }} />}
            </View>
        </Pressable>
    )
}
