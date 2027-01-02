import React, { useEffect, useState } from 'react'
import { ScrollView } from 'react-native'
import { failure, type Project, type Request } from './client'
import { Button, Input, Problem, T, s } from './ui'
import { Select, Sheet } from './KnowledgePieces'
import { readProjects } from './projects'
import { fileWorkPayload } from './fileWorkPayload'
import { newUuid } from './uuid'

type Props = {
    request: Request
    thread: string
    projectId?: string
    mode: 'capture' | 'project'
    close: () => void
}

export default function ChatWork({ request, thread, projectId, mode, close }: Props) {
    const [projects, setProjects] = useState<Project[]>()
    const [project, choose] = useState(projectId ?? '')
    const [name, setName] = useState('')
    const [body, write] = useState('')
    const [error, report] = useState('')
    const [busy, wait] = useState(false)
    const [requestId] = useState(newUuid)
    useEffect(() => {
        if (mode !== 'project') return
        let current = true
        request<unknown>('projects').then(value => {
            if (!current) return
            const rows = readProjects(value).filter(item => !item.closedAt && item.boardEnabled !== false)
            setProjects(rows)
            const selected = rows.find(item => item.id === (projectId ?? project))
            if (selected) choose(selected.id)
            else if (rows[0]) choose(rows[0].id)
            else choose('')
        }).catch(reason => { if (current) report(failure(reason)) })
        return () => { current = false }
    }, [mode, request, projectId])
    async function save() {
        if (busy || !body.trim()) return
        wait(true)
        report('')
        try {
            if (mode === 'capture') {
                await request('fileWorkFromChat', { thread, body: fileWorkPayload(requestId, body) })
            } else {
                if (!project || !name.trim()) return
                await request('fileWorkFromChat', {
                    thread,
                    body: fileWorkPayload(requestId, body, { id: project, title: name }),
                })
            }
            close()
        } catch (reason) {
            report(failure(reason))
        } finally { wait(false) }
    }
    const loading = mode === 'project' && !projects && !error
    return (
        <Sheet title={mode === 'capture' ? 'Capture' : 'Add to project'} busy={busy} close={close}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
                {!!error && <Problem text={error} />}
                {mode === 'capture' ? (
                    <T>This note stays private until you file it onto a project.</T>
                ) : (
                    <T>Every space member will see the title and description you save.</T>
                )}
                {mode === 'project' && <>
                    {loading ? <T>Loading projects…</T> : !projects?.length ? <T>Create or reopen a project before adding this chat as work.</T> : <>
                        <T kind="name">Project</T>
                        <Select title="Project" value={project} choices={projects.map(item => ({ id: item.id, name: item.name }))}
                            choose={choose} />
                    </>}
                    <T kind="name">Title</T>
                    <Input label="Shared title" value={name} editable={!busy} maxLength={200} onChangeText={setName} />
                </>}
                <T kind="name">{mode === 'capture' ? 'Capture' : 'Description'}</T>
                <Input label={mode === 'capture' ? 'Capture' : 'Shared description'} multiline value={body}
                    editable={!busy} maxLength={4000} onChangeText={write} />
                <Button title={mode === 'capture' ? 'Save privately' : 'Add to project'} primary
                    disabled={busy || !body.trim() || (mode === 'project' && (!project || !name.trim() || loading))} press={save} />
            </ScrollView>
        </Sheet>
    )
}
