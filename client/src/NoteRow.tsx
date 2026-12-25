import React, { useEffect, useRef, useState } from 'react'
import { Platform, View } from 'react-native'
import { focusControl } from './Feedback'
import { speak, tooltip } from './findPlatform'
import { Badge } from './KnowledgePieces'
import type { Note } from './records'
import { layout, useTheme } from './theme'
import { Button, Icon, Input, Problem, T, s } from './ui'
import type { Notes } from './useNotes'

/** What a screen reader hears once the words have stopped changing. Nothing of it is seen. */
export function Spoken({ words }: { words: string }) {
    const [said, say] = useState('')
    useEffect(() => {
        const timer = setTimeout(() => {
            say(words)
            if (words) speak(words)
        }, 700)
        return () => clearTimeout(timer)
    }, [words])
    return Platform.OS === 'web' ? (
        <View accessibilityLiveRegion="polite"
            style={{ position: 'absolute', width: layout.line, height: layout.line, overflow: 'hidden', opacity: 0 }}>
            <T>{said}</T>
        </View>
    ) : null
}

type Names = { edit: string; remove: string; field: string }
export const botNoteNames: Names = { edit: 'Edit note', remove: 'Remove note', field: 'Memory note' }
export const aboutNoteNames: Names = { edit: 'Edit note about you', remove: 'Remove note about you', field: 'Note about you' }

export function NoteEditor({ notes, names }: { notes: Notes; names: Names }) {
    const { draft, busy, ready, problem } = notes
    if (!draft) return null
    return (
        <View style={s.group}>
            <Input
                multiline
                autoFocus
                label={names.field}
                value={draft.text}
                onChangeText={notes.write}
                editable={!busy}
                style={{ minHeight: 118, maxHeight: 240, textAlignVertical: 'top' }}
            />
            {!!problem && <Problem text={problem} />}
            {draft.now !== undefined && <>
                <T kind="sub">The note now says</T>
                <T select>{draft.now}</T>
            </>}
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <Button title="Cancel" disabled={busy} press={notes.cancel} />
                <Button title="Save note" primary disabled={busy || !ready} press={notes.save} />
            </View>
        </View>
    )
}

export default function NoteRow({ note, notes, names, by, given, locked, readOnly, locate }: {
    note: Note
    notes: Notes
    names: Names
    /** The bot's name, for a note it wrote. */
    by?: string
    given?: boolean
    /** Another note is being written, and one editor is open at a time. */
    locked: boolean
    readOnly?: boolean
    locate?: () => void
}) {
    const c = useTheme()
    const pencil = useRef<React.ComponentRef<typeof View>>(null)
    const editing = notes.draft?.note?.id === note.id
    const edited = useRef(false)
    const disabled = locked || notes.busy || !!notes.draft
    useEffect(() => {
        if (editing) edited.current = true
        else if (edited.current && !disabled) {
            // The button cannot take the focus until the notes are read again.
            edited.current = false
            focusControl(pencil.current)
        }
    }, [editing, disabled])
    return (
        <View style={[s.group, { paddingVertical: layout.gap, borderBottomWidth: layout.line, borderColor: c.line }]}>
            <View style={s.row}>
                <View style={[s.fill, s.row, { flexWrap: 'wrap' }]}>
                    <T kind="sub">
                        {note.writtenBy === 'bot' && by ? by : 'You'} on {new Date(note.changedAt).toLocaleString()}
                    </T>
                    {given === false && <Badge>Not given</Badge>}
                </View>
                {!editing && <>
                    {!readOnly && <Button title={names.edit} disabled={disabled}
                        ref={node => { pencil.current = node; tooltip(node, 'Edit') }} press={() => notes.compose(note)}>
                        <Icon name="Pencil" color={c.sub} />
                    </Button>}
                    <Button title={names.remove} disabled={disabled}
                        ref={node => tooltip(node, 'Remove')} press={() => notes.remove(note)}>
                        <Icon name="Trash" color={c.sub} />
                    </Button>
                </>}
            </View>
            {names === aboutNoteNames && note.tainted && <T kind="sub">Saved from a chat that read outside text</T>}
            {editing ? <NoteEditor {...{ notes, names }} /> : <T select>{note.text}</T>}
            {!editing && locate && <Button title="Show in chat" disabled={disabled} press={locate}
                style={{ alignSelf: 'flex-start' }} />}
        </View>
    )
}

/** Stands in for the removed note, so the focus has somewhere to go. */
export function Removed({ notes }: { notes: Notes }) {
    const c = useTheme()
    const undo = useRef<React.ComponentRef<typeof View>>(null)
    const { removed, busy } = notes
    const reached = useRef<typeof removed>(undefined)
    useEffect(() => {
        if (busy || !removed || reached.current === removed) return
        reached.current = removed
        focusControl(undo.current)
    }, [removed, busy])
    if (!removed) return null
    return (
        <View style={[s.row, { backgroundColor: c.panel, paddingLeft: layout.inset, borderRadius: layout.control }]}>
            <View accessibilityLiveRegion="polite" style={s.fill}><T>Note removed</T></View>
            <Button ref={undo} title="Undo removal" disabled={busy} press={notes.restore} />
        </View>
    )
}
