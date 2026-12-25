import React, { useEffect, useRef, useState } from 'react'
import { ActivityIndicator, FlatList, Image, View } from 'react-native'
import { Field } from './AutomationControls'
import type { NativePreview } from './attachmentBounds'
import { failure, type Bot, type Request, type StoredFile, type Thread } from './client'
import FilePreview from './FilePreview'
import { Select } from './KnowledgePieces'
import type { FileVersion, LibraryEntry, LibraryPage } from './library'
import { bytes } from './project'
import ShareFile from './ShareFile'
import { layout, useTheme } from './theme'
import { timestamp } from './timestamp'
import { Button, Problem, Row, T, s } from './ui'

type Source = 'all' | 'bot' | 'person'

type Props = {
    request: Request
    bots: Bot[]
    show: (thread: Thread, focus: string) => void
}

const sources: { id: Source; name: string }[] = [
    { id: 'all', name: 'All' },
    { id: 'bot', name: 'Made by a bot' },
    { id: 'person', name: 'Sent by you' },
]

/** Find a file a bot made and open it. */
export default function LibraryScreen({ request, bots, show }: Props) {
    const c = useTheme()
    const [query, setQuery] = useState('')
    const [bot, setBot] = useState('')
    const [source, setSource] = useState<Source>('all')
    const [page, setPage] = useState<LibraryPage>()
    const [error, setError] = useState('')
    const [loading, setLoading] = useState(true)
    const [more, setMore] = useState(false)
    const [preview, setPreview] = useState<LibraryEntry>()
    const [versions, setVersions] = useState<FileVersion[]>()
    const [versionId, setVersionId] = useState('')
    const [saving, setSaving] = useState('')
    const [saveError, setSaveError] = useState('')
    const serial = useRef(0)

    const filtered = !!(query.trim() || bot || source !== 'all')

    async function load(after?: string) {
        const mine = ++serial.current
        if (after) setMore(true)
        else {
            setLoading(true)
            setError('')
        }
        try {
            const next = await request<LibraryPage>('fileLibrary', {
                q: query.trim() || undefined,
                bot: bot || undefined,
                source: source === 'all' ? undefined : source,
                after,
                limit: 50,
            })
            if (mine !== serial.current) return
            setPage(current => after && current
                ? { entries: [...current.entries, ...next.entries], next: next.next }
                : next)
        } catch (problem) {
            if (mine !== serial.current) return
            setError(failure(problem))
            if (!after) setPage(undefined)
        } finally {
            if (mine === serial.current) {
                setLoading(false)
                setMore(false)
            }
        }
    }

    useEffect(() => {
        void load()
        return () => { serial.current += 1 }
    }, [request, query, bot, source])

    async function open(entry: LibraryEntry) {
        setPreview(entry)
        setVersionId(entry.file.id)
        setVersions(undefined)
        setError('')
        if (entry.versionCount < 2) return
        try {
            setVersions(await request<FileVersion[]>('fileVersions', { file: entry.file.id }))
        } catch (problem) {
            setError(failure(problem))
        }
    }

    async function locate(threadId: string, messageId: string) {
        try {
            const thread = await request<Thread>('thread', { thread: threadId })
            show(thread, messageId)
        } catch (problem) {
            setError(failure(problem))
        }
    }

    async function download(file: StoredFile) {
        if (saving) return
        setSaving(file.id)
        setSaveError('')
        try {
            await request('saveAttachment', { file: file.id, name: file.name })
        } catch (problem) {
            setSaveError(failure(problem))
        } finally {
            setSaving('')
        }
    }

    const chosen = versions?.find(item => item.fileId === versionId)
    const shown: StoredFile | undefined = preview && (
        chosen
            ? { ...preview.file, id: chosen.fileId, size: chosen.size }
            : preview.file
    )
    const locateId = chosen?.messageId ?? preview?.messageId

    if (preview && shown) return (
        <FilePreview
            file={shown}
            request={request}
            close={() => { setPreview(undefined); setVersions(undefined); setError('') }}
            actions={
                <View style={{ gap: layout.gap }}>
                    {error ? <Problem text={error} /> : null}
                    {versions && versions.length > 1 && (
                        <Select
                            title="Version"
                            value={versionId}
                            choices={versions.map(item => ({
                                id: item.fileId,
                                name: `Version ${item.version}`,
                            }))}
                            choose={setVersionId}
                        />
                    )}
                    <ShareFile key={shown.id} file={shown} />
                    {locateId ? (
                        <Button title="Go to the message" press={() => void locate(preview.threadId, locateId)} />
                    ) : null}
                </View>
            }
        />
    )

    const empty = page && page.entries.length === 0
    return (
        <View style={[s.fill, s.inset]}>
            <View style={{ gap: layout.gap }}>
                <Field label="Search files" value={query} onChangeText={setQuery} />
                <Select
                    title="Bot"
                    value={bot}
                    choices={[{ id: '', name: 'All bots' }, ...bots.map(item => ({ id: item.id, name: item.name }))]}
                    choose={setBot}
                />
                <View style={{ gap: layout.small }}>
                    <T kind="name">Source</T>
                    <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: layout.small }}>
                        {sources.map(choice => (
                            <Button
                                key={choice.id}
                                title={choice.name}
                                active={source === choice.id}
                                press={() => setSource(choice.id)}
                            />
                        ))}
                    </View>
                </View>
            </View>
            {error ? <Problem text={`DroverHand could not load the files. ${error}`} retry={() => void load()} /> : null}
            {saveError ? <Problem text={saveError} /> : null}
            {loading && !page ? <><ActivityIndicator color={c.live} /><T kind="sub">Loading files.</T></> : null}
            {empty && !filtered ? (
                <View style={{ gap: layout.gap }}>
                    <T>No files yet</T>
                    <T kind="sub">Files your bots share appear here.</T>
                </View>
            ) : null}
            {empty && filtered ? (
                <View style={{ gap: layout.gap }}>
                    <T>No file matches these filters.</T>
                    <Button title="Clear filters" press={() => { setQuery(''); setBot(''); setSource('all') }} />
                </View>
            ) : null}
            {page && page.entries.length > 0 ? (
                <FlatList
                    data={page.entries}
                    keyExtractor={item => item.file.id}
                    onEndReached={() => { if (page.next && !more && !loading) void load(page.next) }}
                    ListFooterComponent={more ? <T kind="sub">Loading more files.</T> : undefined}
                    renderItem={({ item }) => (
                        <View style={{ paddingVertical: layout.gap, minHeight: layout.target, borderBottomWidth: 1, borderColor: c.line, gap: layout.small }}>
                            <Row
                                title={item.file.name}
                                detail={[
                                    kindWords(item.file.kind),
                                    bytes(item.file.size),
                                    timestamp(item.sharedAt, Date.now()),
                                    item.versionCount > 1 ? `Version ${item.versionCount}` : '',
                                    // A personal chat is named by its title, which can be long.
                                    item.botName,
                                ].filter(Boolean).join(', ')}
                                face={item.file.kind === 'image' ? <Thumb file={item.file} request={request} /> : undefined}
                                press={() => void open(item)}
                            />
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                <Button
                                    title={`Download ${item.file.name}`}
                                    disabled={!!saving}
                                    press={() => void download(item.file)}
                                />
                                <Button title="Go to the message" press={() => void locate(item.threadId, item.messageId)} />
                            </View>
                        </View>
                    )}
                />
            ) : null}
        </View>
    )
}

function kindWords(kind: string) {
    if (kind === 'image') return 'Image'
    if (kind === 'text') return 'Text'
    return 'File'
}

function Thumb({ file, request }: { file: StoredFile; request: Request }) {
    const [uri, setUri] = useState<string>()
    useEffect(() => {
        const controller = new AbortController()
        request<NativePreview>('preview', { file: file.id, kind: file.kind, signal: controller.signal })
            .then(result => {
                if (!controller.signal.aborted && typeof result === 'string') setUri(result)
            })
            .catch(() => undefined)
        return () => controller.abort()
    }, [file.id, file.kind, request])
    if (!uri) return <View style={{ width: layout.portrait, height: layout.portrait }} />
    return (
        <Image
            source={{ uri }}
            accessible
            accessibilityLabel={file.caption || file.name}
            style={{ width: layout.portrait, height: layout.portrait }}
        />
    )
}
