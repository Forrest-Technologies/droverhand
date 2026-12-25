import React, { useState } from 'react'
import { View } from 'react-native'
import { noteAnswers, noteTitles, type ChatNote, type NoteApproval } from './chatNotes'
import { failure, type Request } from './client'
import { useTheme } from './theme'
import { Button, Problem, s, T } from './ui'

export function ChatNoteLine({ note, request }: { note: ChatNote; request: Request }) {
    const [busy, work] = useState(false)
    const [reversed, mark] = useState(false)
    const undone = note.undone || reversed
    const [error, warn] = useState('')
    async function undo() {
        if (busy) return
        work(true)
        warn('')
        try {
            await request('undoChatNote', { call: note.call })
            mark(true)
        } catch (e) {
            warn(failure(e))
        } finally {
            work(false)
        }
    }
    return (
        <View accessibilityLiveRegion="polite">
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="sub">{undone ? 'Change undone' : noteTitles[note.action]}</T>
                    <T select>{note.text}</T>
                </View>
                {!undone && <Button title="Undo" disabled={busy} press={undo} />}
            </View>
            {!!error && <Problem text={error} />}
        </View>
    )
}

export function AskAboutNote({ note, disabled, answer }: {
    note: NoteApproval
    disabled: boolean
    answer: (yes: boolean, always?: boolean) => void
}) {
    const c = useTheme()
    const labels = noteAnswers(note.remove)
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">{note.remove ? 'Remove this note from About you?' : note.before ? 'Change this note in About you?' : 'Save this note to About you?'}</T>
            {note.before && <T select>{note.before}</T>}
            {note.before && !note.remove && <T kind="sub">Replace it with</T>}
            {!note.remove && <T select>{note.text}</T>}
            <T kind="sub">Always allow lets your chats in this space save, change and remove notes without asking, even after reading outside text.</T>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <Button title={labels.yes} primary disabled={disabled} press={() => answer(true)} />
                <Button title={labels.always} disabled={disabled} press={() => answer(true, true)} />
                <Button title={labels.no} disabled={disabled} press={() => answer(false)} />
            </View>
        </View>
    )
}
