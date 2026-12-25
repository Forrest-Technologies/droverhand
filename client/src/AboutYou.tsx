import React, { useMemo, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { useDraftExit } from './AutomationControls'
import type { Request } from './client'
import { Pending } from './Feedback'
import { tooltip } from './findPlatform'
import ImportNotes from './ImportNotes'
import NoteRow, { aboutNoteNames, NoteEditor, Removed, Spoken } from './NoteRow'
import type { Note, Origin } from './records'
import { ScreenModal, useSettings } from './ScreenNavigation'
import { everyBot, type SharedMemory } from './sharedMemory'
import { layout, useTheme } from './theme'
import { Button, Problem, Row, SettingSwitch, T, s } from './ui'
import type { Guard } from './useEditorExit'
import { useNotes, type NoteSource } from './useNotes'

const permission = 'Save notes from my chats without asking'
type Locate = (origin: Origin) => void
export function useAboutYou(request: Request) {
    const source = useMemo((): NoteSource<SharedMemory> => ({
        read: () => request('aboutYou'),
        add: text => request('addAboutYou', { text }),
        change: (note, text) => request('changeAboutYou', { note: note.id, text, changedAt: note.changedAt }),
        async remove({ id, text }) {
            await request('removeAboutYou', { note: id })
            // The server keeps nothing of a removed note, so putting it back writes it again.
            return { restore: () => request<Note>('addAboutYou', { text }) }
        },
    }), [request])
    const notes = useNotes(source)
    return {
        ...notes,
        setPermission: (always: boolean) => void notes.run(async () => {
            await request('setChatNotes', { always })
            await notes.load()
        }),
    }
}

export default function AboutYou({ notes, locked, withheld, more, locate }: {
    locate: Locate
    notes: ReturnType<typeof useAboutYou>
    locked: boolean
    /** Why the bot on this screen is given none of them. */
    withheld?: string
    more?: React.ReactNode
}) {
    const { data, failed, draft, busy, problem } = notes
    const add = () => notes.compose(null)
    const disabled = locked || busy || !!draft
    return (
        <View style={s.group}>
            <View>
                <View style={s.row}>
                    <View style={s.fill}><T kind="name">About you</T></View>
                    {data && <Button title="Add a note about you" icon="+" disabled={disabled} press={add}
                        ref={node => tooltip(node, 'Add a note about you')} />}
                    {more}
                </View>
                <T kind="sub">You and your chats save these notes for every bot of yours in this space.</T>
                {!!withheld && <T>{withheld}</T>}
            </View>
            {!failed && data?.savesChatNotesWithoutAsking !== undefined && (
                <View style={s.row}>
                    <View style={s.fill}><T>{permission}</T></View>
                    <SettingSwitch accessibilityLabel={permission} value={data.savesChatNotesWithoutAsking}
                        disabled={disabled} onValueChange={notes.setPermission} />
                </View>
            )}
            {draft && !draft.note && <NoteEditor {...{ notes }} names={aboutNoteNames} />}
            {!draft && !!problem && <Problem text={problem} />}
            {!!failed && <Problem text={failed} retry={() => void notes.load()} />}
            {!data && !failed && <Pending>Loading your notes.</Pending>}
            {data && !data.notes.length && !draft && (
                <View>
                    <T>No notes about you yet</T>
                    <Button title="Add a note" disabled={disabled} press={add} style={s.listAction} />
                </View>
            )}
            {data?.notes.map(note => <NoteRow key={note.id} names={aboutNoteNames} by="Your chat"
                locate={note.origin && (() => locate(note.origin!))} {...{ note, notes, locked }} />)}
        </View>
    )
}

/** The same notes from Settings, for a person who is not in a conversation. */
export function AboutYouSettings({ request, space, locate }: { request: Request; space: string; locate: Locate }) {
    const { panel, choose } = useSettings()
    return (
        <>
            <Row title="About you" detail={'Notes for every bot of yours in ' + space} press={() => choose('aboutYou')} />
            {panel === 'aboutYou' && <Sheet {...{ request, space, locate }} close={() => choose()} />}
        </>
    )
}

function Sheet({ request, space, close, locate }: { request: Request; space: string; close: () => void; locate: Locate }) {
    const c = useTheme()
    const notes = useAboutYou(request)
    const [importing, bring] = useState(false)
    const [receipt, report] = useState('')
    const guard: Guard = useRef(null)
    const { close: leave, prompt } = useDraftExit({ guard, busy: notes.busy, cancel: close }, !!notes.draft && notes.ready)
    if (importing) return (
        <ImportNotes request={request} from={everyBot} close={() => bring(false)} saved={words => {
            report(words)
            void notes.load()
        }} />
    )
    return (
        <ScreenModal visible accessibilityLabel="About you" presentationStyle="pageSheet"
            supportedOrientations={['portrait', 'landscape']}
            onRequestClose={leave}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title="Close notes about you" icon="×" disabled={notes.busy} press={leave} />
                    <View style={s.fill}>
                        <T kind="name">Your notes</T>
                        <T kind="sub" one>{space}</T>
                    </View>
                </View>
                {prompt}
                <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
                    <Removed notes={notes} />
                    {!!receipt && <View><Spoken words={receipt} /><T>{receipt}</T></View>}
                    <AboutYou notes={notes} locked={false} locate={origin => { close(); locate(origin) }} />
                    <Button title="Bring notes in" mark="File" disabled={notes.busy || !!notes.draft}
                        style={{ alignSelf: 'flex-start', marginTop: layout.gap }}
                        press={() => { report(''); bring(true) }} />
                </ScrollView>
            </SafeAreaView>
        </ScreenModal>
    )
}
