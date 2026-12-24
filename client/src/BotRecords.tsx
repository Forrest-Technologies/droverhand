import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, View } from 'react-native'
import { failure, type Request, type Thread, type Bot, type StoredFile } from './client'
import MemoryPanel from './MemoryPanel'
import { exchangeKey, type Exchange, type Origin } from './records'
import { bytes } from './project'
import { useTheme } from './theme'
import { Button, Row, Problem, T, s } from './ui'
import ShareFile from './ShareFile'
import FilePreview from './FilePreview'

type Props = {
    configure?: () => void
    mode: 'Files' | 'Memory'
    bot: Bot
    person: string
    request: Request
    show: (t: Thread, focus: string) => void
}
export default function BotRecords({ configure, mode, bot, person, request, show }: Props) {
    const c = useTheme()
    const [files, setFiles] = useState<Exchange[]>()
    const [preview, view] = useState<StoredFile>()
    const [busy, wait] = useState(false),
        [error, warn] = useState(''),
        [revision, reload] = useState(0)
    const id = bot.id
    useEffect(() => {
        if (mode !== 'Files') return
        let live = true
        warn('')
        request<Exchange[]>('exchanges', { bot: id }).then((rows) => {
            if (live) setFiles(rows)
        }).catch((e) => {
            if (live) warn(failure(e))
        })
        return () => {
            live = false
        }
    }, [request, id, mode, revision])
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
    if (preview) return (
        <FilePreview
            file={preview}
            request={request}
            close={() => view(undefined)}
            actions={<ShareFile key={preview.id} file={preview} />}
        />
    )
    const problem = error && (
        <Problem text={error} retry={mode === 'Files' && !files ? () => reload(revision + 1) : undefined} />
    )
    if (mode === 'Memory')
        return (
            <View style={s.fill}>
                {problem}
                <MemoryPanel {...{ bot, person, request, configure, locate }} locating={busy} />
            </View>
        )
    return (
        <View style={[s.fill, s.inset]}>
            {problem}
            {(busy || (!files && !error)) && <ActivityIndicator color={c.live} />}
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
        </View>
    )
}
