import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, ScrollView, View } from 'react-native'
import { failure, type Request, type Thread, type Bot, type StoredFile } from './client'
import {
    changeNote,
    exchangeKey,
    type Origin,
    type Note,
    type Memory,
    type Receipt,
    type Exchange,
} from './records'
import { bytes } from './project'
import { useTheme } from './theme'
import { Button, Input, Row, Problem, T, s } from './ui'
import ShareFile from './ShareFile'
import FilePreview from './FilePreview'

type Props = {
    configure?: () => void
    mode: 'Files' | 'Memory'
    bot: Bot
    request: Request
    show: (t: Thread, focus: string) => void
}
export default function BotRecords({ configure, mode, bot, request, show }: Props) {
    const c = useTheme()
    const [files, setFiles] = useState<Exchange[]>(),
        [memory, set] = useState<Memory>()
    const [preview, view] = useState<StoredFile>()
    const [editing, edit] = useState<Note | null>(),
        [forget, ask] = useState<Note>()
    const [text, write] = useState(''),
        [receipt, offer] = useState<Receipt>()
    const [busy, wait] = useState(false),
        [error, warn] = useState(''),
        [revision, reload] = useState(0)
    const id = bot.id
    useEffect(() => {
        let live = true
        warn('')
        const result =
            mode === 'Files'
                ? request<Exchange[]>('exchanges', { bot: id }).then((rows) => {
                      if (live) setFiles(rows)
                  })
                : request<Memory>('memory', { bot: id }).then((data) => {
                      if (live) set(data)
                  })
        result.catch((e) => {
            if (live) warn(failure(e))
        })
        return () => {
            live = false
        }
    }, [request, id, mode, revision])
    useEffect(() => {
        if (!receipt) return
        const timer = setTimeout(
            () => offer(undefined),
            Math.max(0, Date.parse(receipt.undoUntil) - Date.now()),
        )
        return () => clearTimeout(timer)
    }, [receipt])
    async function work(task: () => Promise<void>) {
        if (busy) return
        wait(true)
        warn('')
        try {
            await task()
        } catch (e) {
            warn(failure(e))
        } finally {
            wait(false)
        }
    }
    function locate({ threadId, messageId }: Origin) {
        work(async () => {
            const source = await request<Thread>('thread', { thread: threadId })
            if (source.botId !== id) throw new Error('This chat is no longer available.')
            show(source, messageId)
        })
    }
    function refresh() {
        edit(undefined)
        ask(undefined)
        write('')
        set(undefined)
        reload(revision + 1)
    }
    function save() {
        const change = changeNote(editing ?? null, text)
        if (change)
            work(async () => {
                const { action, ...body } = change
                await request(action, { bot: id, ...body })
                refresh()
            })
    }
    function remove(note: Note) {
        work(async () => {
            const receipt = await request<Receipt>('forgetNote', {
                bot: id,
                note: note.id,
                text: note.text,
            })
            offer(receipt)
            refresh()
        })
    }
    function restore(value: Receipt) {
        work(async () => {
            await request('restoreNote', { bot: id, undo: value.undo })
            offer(undefined)
            refresh()
        })
    }
    function compose(note: Note | null) {
        warn('')
        write(note?.text ?? '')
        edit(note)
    }
    if (preview) return (
        <FilePreview
            file={preview}
            request={request}
            close={() => view(undefined)}
            actions={<ShareFile key={preview.id} file={preview} />}
        />
    )
    const problem = error && (
        <Problem text={error} retry={!memory && !files ? () => reload(revision + 1) : undefined} />
    )
    if (editing !== undefined || forget)
        return (
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.page}>
                <View style={s.group}>
                    <T kind="name">
                        {forget ? 'Forget this note?' : editing ? 'Edit memory' : 'Add memory'}
                    </T>
                    <T kind="sub">Your notes with {bot.name}</T>
                    {forget ? (
                        <T select>{forget.text}</T>
                    ) : (
                        <Input
                            multiline
                            autoFocus
                            label="Memory note"
                            value={text}
                            onChangeText={write}
                            editable={!busy}
                            style={{ minHeight: 118, maxHeight: 240, textAlignVertical: 'top' }}
                        />
                    )}
                    {problem}
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        <Button
                            title="Cancel"
                            disabled={busy}
                            press={() => {
                                edit(undefined)
                                ask(undefined)
                                warn('')
                            }}
                        />
                        {forget ? (
                            <Button title="Forget note" disabled={busy} press={() => remove(forget)}>
                                <T kind="name" color={c.error}>
                                    Forget note
                                </T>
                            </Button>
                        ) : (
                            <Button
                                title="Save note"
                                primary
                                disabled={busy || !changeNote(editing ?? null, text)}
                                press={save}
                            />
                        )}
                    </View>
                </View>
            </ScrollView>
        )
    return (
        <View style={[s.fill, s.inset]}>
            {problem}
            {(busy || (!files && !memory && !error)) && <ActivityIndicator color={c.live} />}
            {files && (
                <FlatList
                    data={files}
                    keyExtractor={exchangeKey}
                    ListEmptyComponent={<T kind="sub">No files exchanged with {bot.name} yet.</T>}
                    renderItem={({ item: f }) => (
                        <View
                            style={[
                                s.group,
                                { paddingVertical: 8, borderBottomWidth: 1, borderColor: c.line },
                            ]}
                        >
                            <Row
                                title={f.file.name}
                                detail={bytes(f.file.size) + ' from ' + (f.fromBot ? bot.name : 'you')}
                                press={() => view(f.file)}
                            />
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                <View style={s.fill}>
                                    <T kind="sub">{new Date(f.sharedAt).toLocaleString()}</T>
                                </View>
                                <Button title="Show in chat" disabled={busy} press={() => locate(f)} />
                            </View>
                        </View>
                    )}
                />
            )}
            {memory && (
                <>
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        <View style={s.fill}>
                            <T kind="name">Your notes with {bot.name}</T>
                        </View>
                        {memory.enabled && (
                            <Button title="Add note" disabled={busy} press={() => compose(null)} />
                        )}
                    </View>
                    {!memory.enabled && (
                        <>
                            <T kind="sub">
                                Memory is off for this bot.
                                {!configure ? ' Ask a space admin to turn on personal memory.' : ''}
                            </T>
                            {configure && <Button title="Edit bot behavior" press={configure} />}
                        </>
                    )}
                    {memory.enabled && memory.nearlyFull && (
                        <T color={c.error}>Memory is nearly full.</T>
                    )}
                    {receipt && (
                        <View style={[s.row, { backgroundColor: c.panel, paddingLeft: 12 }]}>
                            <View style={s.fill}>
                                <T>Note removed</T>
                            </View>
                            <Button
                                title="Undo removal"
                                disabled={busy}
                                press={() => restore(receipt)}
                            />
                        </View>
                    )}
                    <FlatList
                        data={memory.notes}
                        keyExtractor={(n) => n.id}
                        ListEmptyComponent={
                            memory.enabled ? <T kind="sub">No saved notes yet.</T> : undefined
                        }
                        renderItem={({ item: n }) => (
                            <View
                                style={[
                                    s.group,
                                    { paddingVertical: 14, borderBottomWidth: 1, borderColor: c.line },
                                ]}
                            >
                                <T kind="sub">
                                    {n.writtenBy === 'bot' ? bot.name : 'You'} on{' '}
                                    {new Date(n.changedAt).toLocaleString()}
                                </T>
                                <T select>{n.text}</T>
                                <View style={[s.row, { flexWrap: 'wrap' }]}>
                                    {n.origin && (
                                        <Button
                                            title="Show in chat"
                                            disabled={busy}
                                            press={() => locate(n.origin!)}
                                        />
                                    )}
                                    {memory.enabled && (
                                        <Button
                                            title="Edit note"
                                            disabled={busy}
                                            press={() => compose(n)}
                                        />
                                    )}
                                    <Button
                                        title="Forget"
                                        disabled={busy}
                                        press={() => {
                                            warn('')
                                            ask(n)
                                        }}
                                    />
                                </View>
                            </View>
                        )}
                    />
                </>
            )}
        </View>
    )
}
