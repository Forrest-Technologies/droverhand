import React, { useEffect, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { failure, type Project, type Request, type Thread } from './client'
import { layout, useTheme } from './theme'
import { Button, Input, Problem, Row, T, s } from './ui'
import { Pending } from './Feedback'
import { Select, Sheet } from './KnowledgePieces'
import { ProjectProblem } from './projects'
import { newUuid } from './uuid'

type Need = {
    kind: string
    sourceId: string
    projectId: string
    projectName: string
    title: string
    action: string
    number?: number
    threadId?: string
    runId?: string
    eventId?: string
}
type Destination = {
    card?: number
    repos?: boolean
    threadId?: string
    eventId?: string
}
type Work = { projectId: string; projectName: string; number: number; title: string; stage: string }
type Flight = {
    id: string
    name: string
    status: string | null
    workingCount: number
    blockedCount: number
    lastMovedAt: string
    quiet: boolean
}
type Capture = { id: string; body: string; source: string; createdAt: string }
type Desk = {
    needsYou: Need[]
    myWork: Work[]
    inFlight: Flight[]
    closedCount: number
    closedProjects: { id: string; name: string }[]
    captures: Capture[]
    quietDays: number
    repositoriesAllowed: boolean
}
type Props = {
    request: Request
    projects: Project[]
    manage: boolean
    removed?: string
    explore: (project: Project, destination?: Destination) => void
    openThread: (thread: Thread) => void
    create: () => void
    boards: (allowed: boolean) => void
}

const statusWords: Record<string, string> = {
    needs_you: 'Needs you',
    blocked: 'Blocked',
    working: 'Working',
    no_work_yet: 'No work yet',
    all_complete: 'All complete',
    planned: 'Planned',
    closed: 'Closed',
}

export function boardsDisabled(error: unknown) {
    return (error instanceof ProjectProblem || (error instanceof Error && 'status' in error))
        && ((error as { code?: string; status?: number }).code === 'boards_disabled'
            || (error as { status?: number }).status === 404)
}

export default function ProjectsDesk({ request, projects, manage, removed, explore, openThread, create, boards }: Props) {
    const [desk, show] = useState<Desk>()
    const [error, report] = useState('')
    const [retry, refresh] = useState(0)
    const [closed, reveal] = useState(false)
    const [sheet, open] = useState<'capture' | 'work' | Capture>()
    const c = useTheme()
    useEffect(() => {
        let current = true
        show(undefined)
        report('')
        request<Desk>('projectsDesk').then(result => {
            if (!current) return
            boards(true)
            show(result)
        }).catch(reason => {
            if (!current) return
            if (boardsDisabled(reason)) {
                boards(false)
                return
            }
            boards(true)
            report(failure(reason))
        })
        return () => { current = false }
    }, [request, retry])
    if (error) return <Problem text={error} retry={() => refresh(n => n + 1)} />
    if (!desk) return <Pending>Loading projects…</Pending>
    const openProjects = projects.filter(project => !project.closedAt && project.boardEnabled !== false)
    function listed(id: string, name: string): Project {
        return projects.find(item => item.id === id) ?? { id, name, description: '', instructions: '' }
    }
    async function openNeed(row: Need) {
        if (row.kind === 'capture') {
            const capture = desk?.captures.find(item => item.id === row.sourceId)
            if (capture) open(capture)
            return
        }
        if (!row.projectId) return
        const project = listed(row.projectId, row.projectName || row.title)
        if (row.kind === 'unconfirmed_link') {
            explore(project, { repos: true, eventId: row.eventId, card: row.number })
            return
        }
        if (row.number) {
            explore(project, { card: row.number, eventId: row.eventId, threadId: row.threadId })
            return
        }
        if (row.threadId) {
            try {
                openThread(await request<Thread>('thread', { thread: row.threadId }))
            } catch (reason) {
                report(failure(reason))
            }
            return
        }
        explore(project, { card: row.number, eventId: row.eventId, threadId: row.threadId })
    }
    return (
        <ScrollView contentContainerStyle={s.page}>
            {!!removed && <View accessibilityLiveRegion="polite"><T>Removed “{removed}”. Conversations were kept.</T></View>}
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <Button title="Add capture" primary mark="Plus" press={() => open('capture')} />
                <Button title="Add work" press={() => open('work')} />
                {manage && !!desk.inFlight.length && <Button title="New project" press={create} />}
            </View>
            <T kind="name">Needs you</T>
            {!desk.needsYou.length ? <T>Nothing needs you right now.</T> : desk.needsYou.map(row => (
                <Row key={`${row.kind}:${row.eventId ?? row.sourceId}:${row.projectId}`} title={row.title} wrap
                    detail={[row.projectName, row.number ? 'P-' + row.number : '', row.action].filter(Boolean).join(' ')}
                    press={() => openNeed(row)} />
            ))}
            <T kind="name">My work</T>
            {!desk.myWork.length ? <T>No open items are assigned to you.</T> : desk.myWork.map(row => (
                <Row key={row.projectId + ':' + row.number} title={'P-' + row.number + ' ' + row.title} wrap
                    detail={row.projectName + ' ' + (statusWords[row.stage] ?? row.stage)}
                    press={() => explore(listed(row.projectId, row.projectName), { card: row.number })} />
            ))}
            <T kind="name">In flight</T>
            {!desk.inFlight.length ? (
                <View style={s.group}>
                    <T kind="name">No project yet</T>
                    <T>{manage ? 'Create a project to plan work with your space.' : 'Ask an admin to create a project.'}</T>
                    {manage && <Button title="New project" press={create} />}
                </View>
            ) : desk.inFlight.map(row => {
                const facts = [
                    row.status ? statusWords[row.status] ?? row.status : '',
                    row.workingCount ? row.workingCount + ' working' : '',
                    row.blockedCount ? row.blockedCount + ' blocked' : '',
                    row.quiet ? 'Quiet' : '',
                    row.lastMovedAt ? new Date(row.lastMovedAt).toLocaleString() : '',
                ].filter(Boolean)
                return <Row key={row.id} title={row.name} wrap detail={facts.join(' ')} press={() => {
                    explore(listed(row.id, row.name))
                }} />
            })}
            {!!desk.closedCount && <>
                <Button title={closed ? 'Hide closed projects' : 'Show closed projects'}
                    press={() => reveal(!closed)} />
                {closed && desk.closedProjects.map(row => (
                    <Row key={row.id} title={row.name} detail="Closed" press={() => {
                        explore(listed(row.id, row.name))
                    }} />
                ))}
            </>}
            {sheet === 'capture' && <CaptureSheet request={request} close={saved => {
                open(undefined)
                if (saved) refresh(n => n + 1)
            }} />}
            {sheet === 'work' && <WorkSheet request={request} projects={openProjects} manage={manage} close={saved => {
                open(undefined)
                if (saved) refresh(n => n + 1)
            }} />}
            {sheet && sheet !== 'capture' && sheet !== 'work' &&
                <FileCaptureSheet request={request} capture={sheet} projects={openProjects} manage={manage}
                    close={saved => {
                        open(undefined)
                        if (saved) refresh(n => n + 1)
                    }} />}
            <View style={{ height: layout.small, backgroundColor: c.base }} />
        </ScrollView>
    )
}

function CaptureSheet({ request, close }: { request: Request; close: (saved: boolean) => void }) {
    const [body, write] = useState('')
    const [error, report] = useState('')
    const [busy, wait] = useState(false)
    const [requestId] = useState(newUuid)
    async function save() {
        if (busy || !body.trim()) return
        wait(true)
        report('')
        try {
            await request('createCapture', { body: { requestId, body: body.trim(), source: 'desk' } })
            close(true)
        } catch (reason) {
            report(failure(reason))
        } finally { wait(false) }
    }
    return (
        <Sheet title="Add capture" busy={busy} close={() => close(false)}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
                {!!error && <Problem text={error} />}
                <T>This note stays private until you file it onto a project.</T>
                <Input label="Capture" multiline value={body} editable={!busy} maxLength={4000} onChangeText={write} />
                <Button title="Save privately" primary disabled={busy || !body.trim()} press={save} />
            </ScrollView>
        </Sheet>
    )
}

function WorkSheet({ request, projects, manage, close }: {
    request: Request; projects: Project[]; manage: boolean; close: (saved: boolean) => void
}) {
    const [project, choose] = useState(projects[0]?.id ?? '')
    const [title, name] = useState('')
    const [body, describe] = useState('')
    const [blocked, reason] = useState('')
    const [stage, setStage] = useState('planned')
    const [error, report] = useState('')
    const [busy, wait] = useState(false)
    const [requestId] = useState(newUuid)
    async function save() {
        if (busy || !project || !title.trim()) return
        wait(true)
        report('')
        try {
            if (stage === 'blocked' && !blocked.trim()) {
                report('Add a reason before blocking this card.')
                return
            }
            await request('createBoardCard', { project, body: {
                requestId, title: title.trim(), body, blocked: stage === 'blocked' ? blocked.trim() : '',
            } })
            close(true)
        } catch (cause) {
            report(failure(cause))
        } finally { wait(false) }
    }
    return (
        <Sheet title="Add work" busy={busy} close={() => close(false)}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
                {!!error && <Problem text={error} />}
                {!projects.length ? <>
                    <T>{manage ? 'Create or reopen a project before adding work.' : 'Ask an admin to create a project.'}</T>
                </> : <>
                    <T kind="name">Project</T>
                    <Select title="Project" value={project} choices={projects.map(item => ({ id: item.id, name: item.name }))}
                        choose={choose} />
                    <T kind="name">Title</T>
                    <Input label="Work title" value={title} editable={!busy} maxLength={200} onChangeText={name} />
                    <T kind="name">Description</T>
                    <Input label="Work description" multiline value={body} editable={!busy} maxLength={8000} onChangeText={describe} />
                    <T kind="name">Place</T>
                    <Select title="Place" value={stage} choices={[{ id: 'planned', name: 'Planned' }, { id: 'blocked', name: 'Blocked' }]}
                        choose={setStage} />
                    {stage === 'blocked' && <>
                        <T kind="name">Blocked reason</T>
                        <Input label="Blocked reason" value={blocked} editable={!busy} maxLength={500} onChangeText={reason} />
                    </>}
                    <Button title="Add work" primary disabled={busy || !title.trim() || (stage === 'blocked' && !blocked.trim())}
                        press={save} />
                </>}
            </ScrollView>
        </Sheet>
    )
}

function FileCaptureSheet({ request, capture, projects, manage, close }: {
    request: Request; capture: Capture; projects: Project[]; manage: boolean; close: (saved: boolean) => void
}) {
    const [project, choose] = useState(projects[0]?.id ?? '')
    const [title, name] = useState(capture.body.slice(0, 200))
    const [body, describe] = useState(capture.body)
    const [error, report] = useState('')
    const [busy, wait] = useState(false)
    const [requestId] = useState(newUuid)
    async function file() {
        if (busy || !project || !title.trim()) return
        wait(true)
        report('')
        try {
            await request('fileCapture', { capture: capture.id, body: {
                requestId, projectId: project, title: title.trim(), body,
            } })
            close(true)
        } catch (reason) {
            report(failure(reason))
        } finally { wait(false) }
    }
    async function discard() {
        if (busy) return
        wait(true)
        report('')
        try {
            await request('discardCapture', { capture: capture.id })
            close(true)
        } catch (reason) {
            report(failure(reason))
        } finally { wait(false) }
    }
    return (
        <Sheet title="File capture" busy={busy} close={() => close(false)}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
                {!!error && <Problem text={error} />}
                <T>Every space member will see the title and description you save.</T>
                {!projects.length ? (
                    <T>{manage ? 'Create or reopen a project before filing this capture.' : 'Ask an admin to create a project.'}</T>
                ) : <>
                    <T kind="name">Project</T>
                    <Select title="Project" value={project} choices={projects.map(item => ({ id: item.id, name: item.name }))}
                        choose={choose} />
                    <T kind="name">Title</T>
                    <Input label="Shared title" value={title} editable={!busy} maxLength={200} onChangeText={name} />
                    <T kind="name">Description</T>
                    <Input label="Shared description" multiline value={body} editable={!busy} maxLength={8000} onChangeText={describe} />
                    <Button title="File as work" primary disabled={busy || !title.trim()} press={file} />
                </>}
                <Button title="Discard capture" destructive disabled={busy} press={discard} />
            </ScrollView>
        </Sheet>
    )
}
