import React, { useMemo, useRef, useState } from 'react'
import { FlatList, View } from 'react-native'
import AboutYou, { useAboutYou } from './AboutYou'
import type { CrewTool } from './botToolGrants'
import { failure, type Bot, type Request } from './client'
import { useOptions } from './EditorChoices'
import { Pending } from './Feedback'
import { tooltip } from './findPlatform'
import ImportNotes from './ImportNotes'
import KeepPrivate from './KeepPrivate'
import { Menu } from './KnowledgePieces'
import {
    countLine,
    filterNotes,
    fitSentence,
    notesFile,
    notesFileName,
    searchShows,
    takesNotes,
    withheldSentence,
} from './memoryNotes'
import NoteRow, { botNoteNames, NoteEditor, Removed, Spoken } from './NoteRow'
import type { Memory, Note, Origin, Receipt } from './records'
import { layout, useTheme } from './theme'
import { Button, Icon, Input, Problem, T, s } from './ui'
import { useNotes, type NoteSource } from './useNotes'

type Props = {
    bot: Bot
    /** The signed-in person's name, for the file of notes. */
    person: string
    request: Request
    /** Given to an admin, who may open the bot's settings and read its tools. */
    configure?: () => void
    locating: boolean
    locate: (origin: Origin) => void
}
const none: ReadonlySet<string> = new Set()

/** What this bot remembers about the person, below what every bot of theirs is given. */
export default function MemoryPanel({ bot, person, request, configure, locating, locate }: Props) {
    const c = useTheme()
    const id = bot.id
    const about = useAboutYou(request)
    const [query, search] = useState('')
    // Notes added or changed since the search changed stay in view, or they would go from under the cursor.
    const [kept, keep] = useState(none)
    const source = useMemo((): NoteSource<Memory> => ({
        read: () => request('memory', { bot: id }),
        add: text => request('addNote', { bot: id, text }),
        change: (note, text) => request('changeNote', { bot: id, note: note.id, text }),
        async remove(note) {
            const receipt = await request<Receipt>('forgetNote', { bot: id, note: note.id, text: note.text })
            return {
                restore: () => request<Note>('restoreNote', { bot: id, undo: receipt.undo }),
                until: Date.parse(receipt.undoUntil),
            }
        },
    }), [request, id])
    const notes = useNotes(source, touched => keep(current => new Set(current).add(touched)))
    const tools = useOptions<CrewTool[]>(request, 'tools', configure ? { bot: id } : null)
    const takes = tools.data && takesNotes(tools.data)

    const [importing, bring] = useState(false)
    const [saving, wait] = useState(false)
    const [receipt, report] = useState('')
    const [problem, warn] = useState('')
    const field = useRef<React.ComponentRef<typeof Input>>(null)

    const memory = notes.data
    const all = memory?.notes ?? []
    const shows = searchShows(all) || !!query
    const words = shows ? query.trim() : ''
    const shown = filterNotes(all, words, kept)
    const locked = !!about.draft || about.busy || locating
    const disabled = locked || notes.busy || !!notes.draft
    const fits = memory && fitSentence(bot.name, memory, takes)

    function find(text: string) {
        search(text)
        keep(none)
    }
    async function save() {
        if (saving) return
        wait(true)
        report('')
        warn('')
        try {
            const now = new Date()
            await request('saveNotesFile', {
                name: notesFileName(bot.handle, now),
                text: notesFile({ bot: bot.name, person, notes: all, now }),
            })
            report('Notes saved.')
        } catch (error) {
            warn('The notes were not saved. ' + failure(error))
        } finally {
            wait(false)
        }
    }

    const heading = memory && (
        <View style={s.row}>
            <View style={s.fill}><T kind="name">Your notes with {bot.name}</T></View>
            {memory.enabled && <Button title="Add note" icon="+" disabled={disabled}
                ref={node => tooltip(node, 'Add note')} press={() => notes.compose(null)} />}
            {!!all.length && (
                <Button title={saving ? `Saving ${bot.name}’s notes` : `Save ${bot.name}’s notes`} disabled={saving}
                    ref={node => tooltip(node, 'Save notes')} press={save}>
                    <Icon name="File" color={c.sub} />
                </Button>
            )}
            {memory.enabled && <Menu title={'More for your notes with ' + bot.name} items={[
                { title: 'Bring notes in', mark: 'File', disabled, press: () => { report(''); bring(true) } },
            ]} />}
        </View>
    )
    const header = (
        <View style={{ gap: layout.section }}>
            <AboutYou notes={about} locate={locate} locked={!!notes.draft || notes.busy || locating}
                withheld={withheldSentence(bot.name, memory, takes)} />
            <View style={s.group}>
                {heading}
                {!!notes.failed && <Problem text={notes.failed} retry={() => void notes.load()} />}
                {!memory && !notes.failed && <Pending>Loading memory…</Pending>}
                {memory && !memory.enabled && (
                    <>
                        <T kind="sub">
                            Memory is off for this bot.
                            {!configure ? ' Ask a space admin to turn on personal memory.' : ''}
                        </T>
                        {configure && <Button title="Edit bot behavior" press={configure} style={s.listAction} />}
                    </>
                )}
                {memory?.keptPrivate !== undefined && (
                    <KeepPrivate bot={bot} request={request} value={memory.keptPrivate} {...{ disabled }} changed={notes.load} />
                )}
                {memory?.enabled && memory.nearlyFull && <T color={c.error}>Memory is nearly full.</T>}
                {!!fits && <T>{fits}</T>}
                {notes.draft && !notes.draft.note && <NoteEditor {...{ notes }} names={botNoteNames} />}
                {!notes.draft && !!notes.problem && <Problem text={notes.problem} />}
                {shows && (
                    <Input ref={field} label="Search these notes" placeholder="Search notes" value={query}
                        onChangeText={find} autoCapitalize="none" autoCorrect={false} returnKeyType="search"
                        submitBehavior="submit"
                        onKeyPress={event => {
                            if (event.nativeEvent.key !== 'Escape' || !query) return
                            event.preventDefault()
                            find('')
                        }} />
                )}
                {!!words && <T kind="sub">{countLine(shown.length, all.length)}</T>}
                <Spoken words={words && countLine(shown.length, all.length)} />
            </View>
        </View>
    )
    return (
        <View style={[s.fill, s.inset]}>
            <Removed notes={about} />
            <Removed notes={notes} />
            {!!receipt && <View accessibilityLiveRegion="polite"><T>{receipt}</T></View>}
            {!!problem && <Problem text={problem} />}
            <FlatList
                data={shown}
                keyExtractor={note => note.id}
                keyboardShouldPersistTaps="handled"
                ListHeaderComponent={header}
                ListEmptyComponent={!memory || notes.draft ? undefined : words ? (
                    <View style={s.group}>
                        <T>No note says “{words}”.</T>
                        <Button title="Show all notes" style={s.listAction} press={() => {
                            find('')
                            field.current?.focus()
                        }} />
                    </View>
                ) : memory.enabled ? <T kind="sub">No saved notes yet.</T> : undefined}
                renderItem={({ item }) => (
                    <NoteRow note={item} names={botNoteNames} by={bot.name} readOnly={!memory?.enabled}
                        {...{ notes, locked }} given={takes === false ? undefined : item.given}
                        locate={item.origin && (() => locate(item.origin!))} />
                )}
            />
            {importing && (
                <ImportNotes request={request} from={id} bot={bot} close={() => bring(false)} saved={line => {
                    report(line)
                    void notes.load()
                    void about.load()
                }} />
            )}
        </View>
    )
}
