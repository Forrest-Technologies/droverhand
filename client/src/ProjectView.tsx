import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, ScrollView, View } from 'react-native'
import {
    failure,
    label,
    type Request,
    type Bot,
    type Thread,
    type Project,
    type StoredFile,
} from './client'
import { Button, Face, Input, Problem, Row, T, s } from './ui'
import { useTheme } from './theme'
import FilePreview from './FilePreview'
import { useEditorExit, type Guard } from './useEditorExit'
import { useBackAction } from './bridge'
import { bytes, projectChanges, projectChatBots } from './project'

type Props = {
    short: boolean
    beforeLeave: Guard
    crewPage: () => void
    project: Project
    request: Request
    manage: boolean
    back: () => void
    show: (thread: Thread, crew: Bot[]) => void
}
type Section = 'Chats' | 'Files' | 'Details'
type FileEntry = { file: StoredFile; uploadedAt: string }

export default function ProjectView({
    short,
    beforeLeave,
    crewPage,
    project,
    request,
    manage,
    back,
    show,
}: Props) {
    const c = useTheme()
    const [tab, select] = useState<Section>('Chats')
    const [item, set] = useState(project),
        [draft, edit] = useState<Project>()
    const [crew, setCrew] = useState<Bot[]>([]),
        [threads, setThreads] = useState<Thread[]>([])
    const [files, setFiles] = useState<FileEntry[]>([]),
        [file, preview] = useState<StoredFile>()
    const [adding, setAdding] = useState(false),
        [name, setName] = useState(''),
        [bot, setBot] = useState<Bot>()
    const [busy, setBusy] = useState(false),
        [loading, setLoading] = useState(true),
        [error, setError] = useState(''),
        [retry, reload] = useState(0)
    const scope = { project: project.id }
    useEffect(() => {
        let mounted = true
        setLoading(true)
        setError('')
        Promise.all([
            request<Project>('getProject', scope),
            request<Bot[]>('bots'),
            request<Thread[]>('project', scope),
            request<FileEntry[]>('projectFiles', scope),
        ])
            .then(([current, bots, list, entries]) => {
                if (mounted) {
                    set(current)
                    setCrew(bots)
                    setThreads(list)
                    setFiles(entries)
                }
            })
            .catch((e) => {
                if (mounted) setError(failure(e))
            })
            .finally(() => {
                if (mounted) setLoading(false)
            })
        return () => {
            mounted = false
        }
    }, [retry, project.id])
    async function work(task: () => Promise<void>) {
        if (busy || loading) return
        setBusy(true)
        setError('')
        try {
            await task()
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    function upload() {
        work(async () => {
            const entry = await request<FileEntry | null>('uploadProjectFile', scope)
            if (entry)
                setFiles((previous) => [entry, ...previous.filter((v) => v.file.id !== entry.file.id)])
        })
    }
    function create() {
        if (!bot || !available.includes(bot) || !name.trim()) return
        work(async () =>
            show(await request<Thread>('create', { ...scope, bot: bot.id, name: name.trim() }), crew),
        )
    }
    const patch = draft && projectChanges(item, draft)
    function save() {
        work(async () => {
            const result = await request<Project>('editProject', { ...scope, ...patch })
            set(result)
            edit(undefined)
        })
    }
    function goBack() {
        if (draft || adding) {
            edit(undefined)
            setAdding(false)
            setName('')
            setBot(undefined)
            setError('')
        } else back()
    }
    const available = projectChatBots(item, crew)
    const [question, ask] = useState(false)
    const { leave, discard } = useEditorExit(
        beforeLeave,
        !!((patch && Object.keys(patch).length) || (adding && (name || bot))),
        busy,
        () => {
            ask(false)
            if (adding || draft) goBack()
        },
        () => ask(true),
    )
    useBackAction(question || !!file || !!draft || adding, () => {
        if (question) ask(false)
        else if (file) preview(undefined)
        else if (draft || adding) leave()
    })
    if (question)
        return (
            <ScrollView contentContainerStyle={s.page}>
                <T kind="title">Discard changes?</T>
                <T>
                    {adding
                        ? 'This chat has not been created.'
                        : 'The project changes have not been saved.'}
                </T>
                <Button title="Keep editing" primary press={() => ask(false)} />
                <Button title="Discard changes" press={discard} />
            </ScrollView>
        )
    const title = draft ? 'Edit project' : adding && !short ? 'New chat' : item.name
    if (file)
        return <FilePreview file={file} {...scope} request={request} close={() => preview(undefined)} />
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button
                    title={draft || adding ? 'Cancel' : 'All projects'}
                    disabled={busy}
                    icon="‹"
                    press={() => (draft || adding ? leave() : goBack())}
                />
                <View style={s.fill}>
                    <T one kind="name">
                        {title}
                    </T>
                </View>
                {busy || loading ? (
                    <ActivityIndicator accessibilityLabel="Loading project" color={c.live} />
                ) : draft ? (
                    <Button
                        title="Save"
                        primary
                        press={save}
                        disabled={!draft.name.trim() || !Object.keys(patch || {}).length}
                    />
                ) : adding ? (
                    <Button title="Create" primary press={create} disabled={!name.trim() || !bot} />
                ) : (
                    <Button title="Refresh project" icon="↻" press={() => reload((v) => v + 1)} />
                )}
            </View>
            <View style={[s.fill, { width: '100%', maxWidth: 746, alignSelf: 'center' }]}>
                {!!error && <Problem text={error} />}
                {draft ? (
                    <FlatList
                        keyboardShouldPersistTaps="handled"
                        data={crew}
                        contentContainerStyle={s.inset}
                        keyExtractor={(b) => b.id}
                        ListHeaderComponent={
                            <View style={{ gap: 10 }}>
                                <T kind="name">Name</T>
                                <Input
                                    label="Project name"
                                    value={draft.name}
                                    onChangeText={(name) => edit({ ...draft, name })}
                                />
                                <T kind="name">Description</T>
                                <Input
                                    label="Description"
                                    multiline
                                    value={draft.description}
                                    onChangeText={(description) => edit({ ...draft, description })}
                                />
                                <T kind="name">Shared instructions</T>
                                <Input
                                    label="Shared instructions"
                                    multiline
                                    style={{ minHeight: 96, maxHeight: 196, textAlignVertical: 'top' }}
                                    value={draft.instructions}
                                    onChangeText={(instructions) => edit({ ...draft, instructions })}
                                />
                                <T kind="name">Assigned bots</T>
                                <T kind="sub">
                                    {draft.botIds?.length
                                        ? 'Only assigned bots can join new project chats.'
                                        : 'With no assignments, any active bot can join a new chat.'}
                                </T>
                            </View>
                        }
                        renderItem={({ item: b }) => {
                            const previous = draft.botIds || [],
                                included = previous.includes(b.id)
                            return (
                                <Row
                                    title={b.name}
                                    face={<Face bot={b} />}
                                    active={included}
                                    tag={included ? 'Assigned' : undefined}
                                    press={() =>
                                        edit({
                                            ...draft,
                                            botIds: included
                                                ? previous.filter((id) => id !== b.id)
                                                : [...previous, b.id],
                                        })
                                    }
                                />
                            )
                        }}
                    />
                ) : adding ? (
                    <FlatList
                        keyboardShouldPersistTaps="handled"
                        data={available}
                        contentContainerStyle={[s.inset, short && { paddingVertical: 8, gap: 6 }]}
                        keyExtractor={(b) => b.id}
                        ListHeaderComponent={
                            <View style={{ gap: short ? 6 : 12 }}>
                                {!short && (
                                    <T kind="name" one>
                                        {item.name}
                                    </T>
                                )}
                                <T kind="sub">Private chat with project instructions and files.</T>
                                <Input
                                    label="Chat title"
                                    autoFocus
                                    returnKeyType={bot ? 'go' : 'done'}
                                    value={name}
                                    onChangeText={setName}
                                    onSubmitEditing={create}
                                />
                                <T kind="name">Choose a bot</T>
                            </View>
                        }
                        renderItem={({ item: b }) => (
                            <Row
                                title={b.name}
                                face={<Face bot={b} />}
                                detail={b.purpose}
                                active={bot?.id === b.id}
                                press={() => setBot(b)}
                            />
                        )}
                        ListEmptyComponent={<T>No active bots are available.</T>}
                    />
                ) : (
                    <>
                        <View style={[s.row, { paddingHorizontal: 12, gap: 4 }]}>
                            {(['Chats', 'Files', 'Details'] as const).map((t) => (
                                <Button
                                    title={t}
                                    active={tab === t}
                                    key={t}
                                    disabled={busy}
                                    style={{ flex: 1, paddingHorizontal: 4 }}
                                    press={() => select(t)}
                                />
                            ))}
                        </View>
                        {loading ? null : tab === 'Chats' ? (
                            <FlatList
                                data={threads}
                                contentContainerStyle={s.inset}
                                keyExtractor={(t) => t.id}
                                ListHeaderComponent={
                                    error ? undefined : available.length ? (
                                        <Button title="New chat" primary press={() => setAdding(true)} />
                                    ) : (
                                        <View style={s.group}>
                                            <T kind="name">No active bots for new chats</T>
                                            <T>
                                                {manage
                                                    ? 'Check the project’s assignments or resume a bot in Crew.'
                                                    : 'Ask a space admin to make a bot available for this project.'}
                                            </T>
                                            {manage && <Button title="Open crew" press={crewPage} />}
                                        </View>
                                    )
                                }
                                renderItem={({ item: t }) => {
                                    const bot = crew.find((b) => b.id === t.botId)
                                    return (
                                        <Row
                                            title={label(t)}
                                            detail={bot?.name}
                                            face={<Face bot={bot} />}
                                            tag={
                                                t.attention?.waitingForYou
                                                    ? 'Approval'
                                                    : t.activeRunId
                                                      ? 'Working'
                                                      : undefined
                                            }
                                            press={() => show(t, crew)}
                                        />
                                    )
                                }}
                                ListEmptyComponent={
                                    !error ? <T>No chats in this project.</T> : undefined
                                }
                            />
                        ) : tab === 'Files' ? (
                            <FlatList
                                data={files}
                                contentContainerStyle={s.inset}
                                keyExtractor={(v) => v.file.id}
                                ListHeaderComponent={
                                    manage ? (
                                        <View style={{ gap: 10 }}>
                                            <T kind="sub">Files here are shared in this project.</T>
                                            <Button
                                                title="Upload file"
                                                primary
                                                disabled={busy}
                                                press={upload}
                                            />
                                        </View>
                                    ) : undefined
                                }
                                renderItem={({ item: { file } }) => (
                                    <Row
                                        title={file.name}
                                        detail={bytes(file.size)}
                                        press={() => preview(file)}
                                    />
                                )}
                                ListEmptyComponent={!error ? <T>No shared files.</T> : undefined}
                            />
                        ) : (
                            <ScrollView contentContainerStyle={s.inset}>
                                {manage && (
                                    <Button title="Edit project" primary press={() => edit(item)} />
                                )}
                                {!!item.description && <T select>{item.description}</T>}
                                <T kind="name">Shared instructions</T>
                                <T select>{item.instructions || 'No shared instructions.'}</T>
                                <T kind="name">Assigned bots</T>
                                <T>
                                    {crew
                                        .filter((v) => item.botIds?.includes(v.id))
                                        .map((b) => b.name)
                                        .join(', ') ||
                                        (item.botIds?.length
                                            ? 'Assigned bots are unavailable.'
                                            : 'All active bots can start chats here.')}
                                </T>
                            </ScrollView>
                        )}
                    </>
                )}
            </View>
        </View>
    )
}
