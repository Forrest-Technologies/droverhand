import ProjectBoard from './ProjectBoard'
import SectionPane from './SectionPane'
import { Pending } from './Feedback'
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { FlatList, ScrollView, StyleSheet, View } from 'react-native'
import {
    failure,
    label,
    type Request,
    type Bot,
    type Thread,
    type Project,
    type StoredFile,
} from './client'
import { Button, Face, Icon, Input, Problem, Row, T, s } from './ui'
import { useTheme } from './theme'
import FilePreview from './FilePreview'
import { useEditorExit, type Guard } from './useEditorExit'
import { useBackAction } from './bridge'
import { Confirmation, DiscardChanges } from './AutomationControls'
import { bytes, downloadFile, projectChanges, projectChatBots, removeConfirmed } from './project'
import { ProjectKnowledge, ProjectKnowledgeChoice } from './ProjectKnowledge'
import { useRowFocus } from './useRowFocus'

type Props = {
    short: boolean
    beforeLeave: Guard
    crewPage: () => void
    openKnowledge: (base: string) => void
    project: Project
    /** The file to bring into view. Each new object asks again. */
    opening?: { id: string }
    request: Request
    manage: boolean
    back: () => void
    removed: (name: string) => void
    show: (thread: Thread, crew: Bot[]) => void
}
type Section = 'Board' | 'Chats' | 'Files' | 'Details'
type FileEntry = { file: StoredFile; uploadedAt: string }

export default function ProjectView({
    short,
    beforeLeave,
    crewPage,
    openKnowledge,
    project,
    opening,
    request,
    manage,
    back,
    removed,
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
    const [loaded, setLoaded] = useState<{ id: string; request: Request; retry: number }>()
    const ready = loaded?.id === project.id && loaded.request === request
    const [removal, review] = useState<{ project: Project; file?: StoredFile }>()
    const [downloading, setDownloading] = useState<string>()
    const [notice, report] = useState('')
    const active = useRef<AbortController | null>(null)
    useLayoutEffect(() => () => active.current?.abort(), [request])

    useEffect(() => {
        let mounted = true
        report('')
        setLoading(true)
        setError('')
        Promise.all([
            request<Project>('getProject', scope),
            request<Bot[]>('bots'),
            request<Thread[]>('project', scope),
            request<FileEntry[]>('projectFiles', scope),
        ])
            .then(([current, bots, list, entries]) => {
                if (current.id !== project.id) throw new Error('The project changed. Refresh Projects.')
                if (mounted) {
                    setLoaded({ id: project.id, request, retry })
                    if (!current.boardsAllowed || !current.showProjectBoards || !current.boardEnabled)
                        select(section => section === 'Board' ? 'Details' : section)
                    set(current)
                    setCrew(bots)
                    setThreads(list)
                    setFiles(entries)
                }
            })
            .catch((e) => {
                if (mounted) {
                    setLoaded(undefined)
                    setError(failure(e))
                }
            })
            .finally(() => {
                if (mounted) setLoading(false)
            })
        return () => {
            mounted = false
        }
    }, [retry, project.id, request])
    const fileRows = useMemo(() => files.map(entry => ({ ...entry, key: entry.file.id })), [files])
    const { list, land, hold } = useRowFocus(fileRows)
    const landed = useRef<{ id: string }>(undefined)
    // A project that opens for a file has a fresh list. Later the list can be older than the search that found the file.
    const checked = useRef(opening)
    useEffect(() => {
        if (!ready || loading || !opening || landed.current === opening) return
        preview(undefined)
        select('Files')
        if (!files.some(entry => entry.file.id === opening.id)) {
            if (checked.current !== opening) {
                checked.current = opening
                return reload(count => count + 1)
            }
            report('That file is no longer in this project.')
        }
        else if (tab === 'Files' && !file) land(opening.id)
        else return
        landed.current = opening
    }, [ready, loading, opening, tab, file])
    async function work(task: (signal: AbortSignal) => Promise<void>) {
        if (active.current || !ready || loading) return
        const controller = new AbortController()
        active.current = controller
        report('')
        setBusy(true)
        setError('')
        try {
            await task(controller.signal)
        } catch (e) {
            if (!controller.signal.aborted) setError(failure(e))
        } finally {
            active.current = null
            setDownloading(undefined)
            setBusy(false)
        }
    }
    function download(target: StoredFile) {
        work(async (signal) => {
            setDownloading(target.id)
            const receipt = await downloadFile(request, project.id, target, signal)
            if (!signal.aborted) report(receipt)
        })
    }
    function confirm() {
        if (!manage || !removal || removal.project !== item || item.id !== project.id) return
        const target = removal.file
        if (target && !files.some((entry) => entry.file === target)) return
        work(async (signal) => {
            try {
                await removeConfirmed(request, project.id, target, signal, item.boardEnabled != null)
                if (signal.aborted) return
                if (!target) return removed(item.name)
                setFiles((rows) => rows.filter((entry) => entry.file.id !== target.id))
                report('Removed ' + target.name + '.')
            } catch (e) {
                if (!signal.aborted) setError(failure(e) + ' Refresh before trying again.')
            } finally {
                review(undefined)
            }
        })
    }
    function downloadButton(target: StoredFile) {
        const running = downloading === target.id
        return (
            <Button
                title={(running ? 'Cancel download of ' : 'Download ') + target.name}
                disabled={loading || (busy && !running)}
                press={() => {
                    if (!running) return download(target)
                    active.current?.abort()
                    report('Download cancelled.')
                }}
            >
                <T color={c.intent}>{running ? 'Cancel download' : 'Download'}</T>
            </Button>
        )
    }
    const feedback = error ? <Problem text={error} /> : notice ? (
        <View accessibilityLiveRegion="polite" style={s.panel}>
            <T lines={2}>{notice}</T>
        </View>
    ) : null
    function removeButton(target?: StoredFile) {
        const label = target ? 'Remove' : 'Remove project'
        return (
            <Button
                title={target ? 'Remove ' + target.name : label}
                disabled={busy || loading}
                style={{ alignSelf: 'flex-start' }}
                press={() => review({ project: item, file: target })}
            >
                <View style={s.row}>
                    <Icon name="Trash" color={c.error} />
                    <T color={c.error}>{label}</T>
                </View>
            </Button>
        )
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
        work(async (signal) => {
            const created = await request<Thread>('create', { ...scope, bot: bot.id, name: name.trim() })
            if (!signal.aborted) show(created, crew)
        })
    }
    const patch = draft && projectChanges(item, draft)
    function save() {
        work(async () => {
            const result = await request<Project>('editProject', { ...scope, ...patch })
            if (result.id !== project.id) throw new Error('The project changed. Refresh Projects.')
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
    const [options, showOptions] = useState(false)
    const visible = ready && item.boardsAllowed && item.showProjectBoards === true
    const boardOn = visible && item.boardEnabled
    function changeVisibility() {
        work(async signal => {
            const result = await request<{ enabled: boolean }>('setBoardPreference', { enabled: !visible })
            if (!signal.aborted) set({ ...item, showProjectBoards: result.enabled })
        })
    }
    const tabs: Section[] = boardOn ? ['Chats', 'Board', 'Files', 'Details'] : ['Chats', 'Files', 'Details']
    const available = projectChatBots(item, crew)
    function configureBoard() {
        work(async signal => {
            const result = await request<{ enabled: boolean }>('configureBoard', { ...scope, enabled: !boardOn })
            if (signal.aborted) return
            set({ ...item, boardEnabled: result.enabled })
            if (result.enabled) select('Board')
        })
    }
    const [question, ask] = useState(false)
    const [resume, returning] = useState(false)
    function stay() {
        returning(true)
        ask(false)
    }
    useEffect(() => {
        if (!question) returning(false)
    }, [question])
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
        if (question) stay()
        else if (file && !busy) preview(undefined)
        else if (draft || adding) leave()
    })
    if (question)
        return (
            <DiscardChanges stay={stay} discard={discard}>
                {adding ? 'This chat has not been created.' : 'The project changes have not been saved.'}
            </DiscardChanges>
        )
    const title = draft ? 'Edit project' : adding && !short ? 'New chat' : item.name
    if (file)
        return (
            <FilePreview
                file={file}
                {...scope}
                request={request}
                actions={
                    <>
                        {downloadButton(file)}
                        {feedback}
                    </>
                }
                close={() => {
                    active.current?.abort()
                    preview(undefined)
                }}
            />
        )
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
                    <View accessibilityLabel={loading ? 'Loading project' : undefined} style={{ flexShrink: 1 }}>
                        <Pending focus={ready && loading}>{loading ? (ready ? 'Refreshing project…' : 'Loading project…') : downloading ? 'Downloading…' :
                            draft || tab === 'Details' && !removal ? 'Saving…' : adding ? 'Creating chat…' : removal ? 'Removing…' : 'Uploading…'}</Pending>
                    </View>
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
            <View style={[s.fill, s.workspace]}>
                {feedback}
                {removal && (
                    <Confirmation
                        title={'Remove “' + (removal.file?.name ?? item.name) + '”?'}
                        summary={
                            removal.file
                                ? 'This permanently deletes the shared file (' + bytes(removal.file.size) +
                                  ') from “' + item.name + '” for everyone. Other files and conversations stay.'
                                : 'Conversations stay in Chats without this project. This permanently deletes all project files and any sandbox secrets saved for this project.' +
                                  (item.boardEnabled != null ? ' It also deletes the board, all cards and their history.' : '')
                        }
                        action={removal.file ? 'Remove file' : 'Remove project'}
                        danger
                        busy={busy}
                        cancel={() => review(undefined)}
                        confirm={confirm}
                    />
                )}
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
                                    autoFocus={resume}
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
                                {draft.knowledgeBaseId !== undefined && (
                                    <ProjectKnowledgeChoice project={draft} bots={crew} request={request}
                                        choose={(knowledgeBaseId) => edit({ ...draft, knowledgeBaseId })} />
                                )}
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
                    <SectionPane tabs={tabs.map((t) => (
                            <Button
                                title={t === 'Files' ? 'Project files' : t} label={t}
                                active={tab === t}
                                key={t}
                                disabled={busy}
                                style={{ flexGrow: 1 }}
                                press={() => {
                                    report('')
                                    if (ready) setError('')
                                    select(t)
                                }}
                            />
                        ))}>
                        {!ready ? null : tab === 'Chats' ? (
                            <FlatList
                                data={threads}
                                contentContainerStyle={s.inset}
                                keyExtractor={(t) => t.id}
                                ListHeaderComponent={
                                    error ? undefined : available.length ? (
                                        <Button title="New chat" mark="Plus" style={s.listAction}
                                            disabled={loading} primary press={() => setAdding(true)} />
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
                                            disabled={loading}
                                            press={() => show(t, crew)}
                                        />
                                    )
                                }}
                                ListEmptyComponent={
                                    !error ? <T>No chats in this project.</T> : undefined
                                }
                            />
                        ) : tab === 'Board' && boardOn ? (
                            <ProjectBoard manage={manage} key={loaded.retry} project={item.id} bots={available} request={request} />
                        ) : tab === 'Files' ? (
                            <FlatList
                                {...list}
                                data={fileRows}
                                contentContainerStyle={s.inset}
                                keyExtractor={(v) => v.key}
                                ListHeaderComponent={
                                    manage ? (
                                        <View style={{ gap: 10 }}>
                                            <T kind="sub">Files here are shared in this project.</T>
                                            <Button
                                                title="Upload file"
                                                style={s.listAction}
                                                primary
                                                disabled={busy || loading}
                                                press={upload}
                                            />
                                        </View>
                                    ) : undefined
                                }
                                renderItem={({ item: { file } }) => (
                                    <View style={[s.row, {
                                        flexWrap: 'wrap',
                                        rowGap: 0,
                                        justifyContent: 'flex-end',
                                        borderBottomWidth: StyleSheet.hairlineWidth,
                                        borderColor: c.line,
                                    }]}>
                                        <Button
                                            title={file.name}
                                            ref={hold(file.id)}
                                            disabled={busy || loading}
                                            style={[s.item, { flexGrow: 1, flexBasis: '50%' },
                                                file.id === opening?.id && { backgroundColor: c.over }]}
                                            press={() => {
                                                report('')
                                                setError('')
                                                preview(file)
                                            }}
                                        >
                                            <Icon name="File" color={c.sub} />
                                            <View style={s.fill}>
                                                <T kind="name" lines={2}>{file.name}</T>
                                                <T kind="sub">{bytes(file.size)}</T>
                                            </View>
                                        </Button>
                                        <View style={[s.row, { flexWrap: 'wrap', maxWidth: '100%' }]}>
                                            {downloadButton(file)}
                                            {manage && removeButton(file)}
                                        </View>
                                    </View>
                                )}
                                ListEmptyComponent={!error ? <T>No shared files.</T> : undefined}
                            />
                        ) : (
                            <ScrollView contentContainerStyle={s.inset}>
                                {manage && (
                                    <Button title="Edit project" style={s.listAction}
                                        disabled={loading} primary press={() => edit(item)} />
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
                                {item.knowledgeBaseId !== undefined && (
                                    <ProjectKnowledge project={item} bots={crew} request={request} open={openKnowledge} />
                                )}
                                {ready && item.boardsAllowed && (
                                    <>
                                        <Button title={options ? 'Hide optional tools' : 'Show optional tools'}
                                            style={s.listAction} press={() => showOptions(!options)} />
                                        {options && (
                                            <>
                                                <T>Show project boards and their bot tools for you in this space.
                                                    Hiding them keeps shared boards and automation running.</T>
                                                <Button title={visible ? 'Hide project boards' : 'Show project boards'}
                                                    disabled={busy || loading} style={s.listAction} press={changeVisibility} />
                                            </>
                                        )}
                                    </>
                                )}
                                {manage && visible && (
                                    <Button title={boardOn ? 'Disable board' : 'Enable board'} disabled={busy || loading}
                                        style={s.listAction} press={configureBoard} />
                                )}
                                {manage && removeButton()}
                            </ScrollView>
                        )}
                    </SectionPane>
                )}
            </View>
        </View>
    )
}
