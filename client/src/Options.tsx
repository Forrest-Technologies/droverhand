import { addresses } from './browserHistory'
import { ScreenModal } from './ScreenNavigation'
import Copy from './Copy'
import { acceptsBot } from './project'
import { Pending } from './Feedback'
import React, { useEffect, useMemo, useState } from 'react'
import {
    FlatList,
    ScrollView,
    Keyboard,
    SafeAreaView,
    View,
} from 'react-native'
import { failure, type Thread, type Project, type Request } from './client'
import { Button, Input, Row, T, Problem, s } from './ui'
import { Disclosure } from './Feedback'
import type { ModelInfo } from './catalog'
import { ApiError } from './http'
import { conversationChoices, conversationKey, loadingModels } from './modelChoice'
import ModelList from './ModelList'
import { Summary } from './Summary'
import { layout, useTheme } from './theme'

type Model = {
    name: string
    model: string
    provider?: string
    kindName?: string
    connectionId?: string
    reasoningEfforts?: string[]
    webSearch: boolean
}
type Choice = {
    chosen?: string
    chosenConnectionId?: string
    botModel: string
    botModelName: string
    botModelConnectionId?: string
    reasoningEffort?: string
    webSearch?: string
    models: Model[]
    unavailable: { name: string; problem: string; connectionId: string }[]
}
/** What each connection's catalog says about its models. The list is whole without it, so a failure leaves only names. */
async function factsOf(request: Request, choice: Choice) {
    const connections = new Set([choice.botModelConnectionId, ...choice.models.map(item => item.connectionId)])
    const facts = new Map<string, string[]>()
    await Promise.allSettled([...connections].map(async connection => {
        if (!connection) return
        for (const { model, facts: known } of await request<ModelInfo[]>('catalog', { connection }))
            if (known) facts.set(conversationKey(model, connection), known)
    }))
    return facts
}
type Option = { key: string; name: string; info?: string; chosen: boolean; apply?: () => void }
type Props = {
    locked: boolean
    bot: string
    thread: Thread
    request: Request
    close: () => void
    updated: (t: Thread, started?: number) => void
    inboxVersion?: () => number
    changed: (name: string) => void
}
export default function Options({ locked, bot, thread, request, close, updated, inboxVersion, changed }: Props) {
    const c = useTheme()
    const [tab, setTab] = useState<'Model' | 'Project' | 'Context' | 'Export'>('Model')
    const [receipt, setReceipt] = useState<string | null>(null)
    const [data, setData] = useState<Choice & { facts: ReadonlyMap<string, string[]> }>()
    const [projects, setProjects] = useState<Project[]>()
    const [busy, setBusy] = useState(false),
        [error, setError] = useState('')
    const [query, setQuery] = useState(''),
        [retry, refresh] = useState(0)
    const [selected, setSelected] = useState<Model | null | undefined>()
    const [effort, setEffort] = useState<string | null>(null),
        [search, setSearch] = useState<string | null>(null)
    useEffect(() => { setQuery('') }, [tab, thread.id])
    useEffect(() => {
        Keyboard.dismiss()
        let mounted = true
        setError('')
        setData(undefined)
        setProjects(undefined)
        setSelected(undefined)
        setReceipt(null)
        if (tab === 'Context' || tab === 'Export') return
        const task =
            tab === 'Model'
                ? request<Choice>('models', { thread: thread.id }).then(async (v) => {
                      const facts = await factsOf(request, v)
                      if (mounted) setData({ ...v, facts })
                  })
                : request<Project[]>('projects').then((v) => {
                      if (mounted) setProjects(v)
                  })
        task.catch((e) => {
            if (mounted) setError(failure(e))
        })
        return () => {
            mounted = false
        }
    }, [tab, retry, thread.id, request])
    async function apply(task: () => Promise<void>) {
        if (busy) return
        setBusy(true)
        setError('')
        try {
            await task()
            close()
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    async function download(format: 'markdown' | 'json') {
        if (busy) return
        setBusy(true)
        setReceipt(null)
        setError('')
        try {
            setReceipt(await request<string | null>('export', { thread: thread.id, format }))
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    const link = addresses?.link(thread.id)
    const cleared = thread.contextFromPosition != null
    function changeContext() {
        if (locked) return
        apply(async () => {
            const started = inboxVersion?.()
            updated(
                await request<Thread>(cleared ? 'restoreContext' : 'clearContext', {
                    thread: thread.id,
                }),
                started,
            )
        })
    }
    function move(project?: string) {
        apply(async () => {
            const started = inboxVersion?.()
            updated(await request<Thread>('move', { thread: thread.id, project }), started)
        })
    }
    function select(model: Model | null, current: boolean) {
        setSelected(model)
        setEffort(current ? (data?.reasoningEffort ?? null) : null)
        setSearch(current ? (data?.webSearch ?? null) : null)
    }
    function save() {
        apply(async () => {
            const result = await request<Choice>('choose', {
                thread: thread.id,
                model: selected?.model,
                connection: selected?.connectionId,
                effort,
                search,
            }).catch(error => {
                // A choice the server refuses goes back to the model that is still in use.
                if (error instanceof ApiError && error.status >= 400 && error.status < 500) setSelected(undefined)
                throw error
            })
            changed(
                result.models.find(
                    (m) => m.model === result.chosen && m.connectionId === result.chosenConnectionId,
                )?.name || result.botModelName,
            )
        })
    }
    const options: Option[] = []
    if (tab === 'Project' && projects) {
        options.push({ key: 'none', name: 'No project', chosen: !thread.projectId, apply: () => move() })
        for (const p of projects)
            if (p.id === thread.projectId || acceptsBot(p, thread.botId))
                options.push({
                    key: p.id,
                    name: p.name,
                    info: p.description,
                    chosen: p.id === thread.projectId,
                    apply: () => move(p.id),
                })
    }
    const models = useMemo(() => data ? conversationChoices(data, thread.isYours ? '' : bot, data.facts) : [], [data, bot])
    const chosen = data && conversationKey(data.chosen, data.chosenConnectionId)
    const actual =
        selected ??
        data?.models.find(
            (m) => m.model === data.botModel && m.connectionId === data.botModelConnectionId,
        )
    const rows = options.filter((o) =>
        (o.name + ' ' + (o.info || '')).toLowerCase().includes(query.trim().toLowerCase()),
    )
    return (
        <ScreenModal
            visible
            onRequestClose={() => {
                if (!busy) close()
            }}
            presentationStyle="pageSheet"
            supportedOrientations={['portrait', 'landscape']}
            animationType="none"
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <View style={s.fill}>
                        <T kind="name">This chat</T>
                    </View>
                    <Button title="Close" disabled={busy} icon="×" press={close} />
                </View>
                <View style={[s.page, s.fill]}>
                    {selected === undefined ? (
                        <>
                            <View style={[s.row, { flexWrap: 'wrap', gap: 3 }]}>
                                <Button
                                    title="Model"
                                    active={tab === 'Model'}
                                    disabled={busy}
                                    press={() => setTab('Model')}
                                />
                                {!thread.isMain && !thread.isYours && (
                                    <Button
                                        title="Project"
                                        active={tab === 'Project'}
                                        disabled={busy}
                                        press={() => setTab('Project')}
                                    />
                                )}
                                <Button
                                    title="Context"
                                    active={tab === 'Context'}
                                    disabled={busy}
                                    press={() => setTab('Context')}
                                />
                                <Button
                                    title="Export"
                                    active={tab === 'Export'}
                                    disabled={busy}
                                    press={() => setTab('Export')}
                                />
                            </View>
                            {tab === 'Export' ? (
                                <ScrollView contentContainerStyle={s.group}>
                                    {link && <Copy text={link} label="Copy link to this chat" showOnFailure />}
                                    <T kind="name">Save a copy of this chat</T>
                                    <T>
                                        Includes the full conversation and file names. Attachments and
                                        tool outputs stay on the server.
                                    </T>
                                    <Button
                                        title="Save Markdown"
                                        primary
                                        disabled={busy}
                                        press={() => download('markdown')}
                                    />
                                    <Button
                                        title="Save JSON"
                                        disabled={busy}
                                        press={() => download('json')}
                                    />
                                    {busy ? (
                                        <Pending>Preparing export…</Pending>
                                    ) : receipt ? (
                                        <T kind="sub">{receipt}</T>
                                    ) : null}
                                </ScrollView>
                            ) : tab === 'Context' ? (
                                <ScrollView contentContainerStyle={s.group}>
                                    {thread.isMain && <Disclosure title="Conversation summary">
                                        <Summary request={request} thread={thread.id} />
                                    </Disclosure>}
                                    <T kind="name">
                                        {cleared ? 'Earlier context is off' : 'Start fresh in this chat'}
                                    </T>
                                    <T>
                                        {cleared
                                            ? 'Only messages since the reset are included. Restore context to include earlier messages in future replies.'
                                            : 'Future replies will use only new messages. You can still read the conversation and restore its context here.'}
                                    </T>
                                    {locked && (
                                        <T kind="sub">
                                            Wait for the chat to finish loading and all runs to end.
                                        </T>
                                    )}
                                    <Button
                                        title={cleared ? 'Restore context' : 'Reset context'}
                                        primary
                                        disabled={busy || locked}
                                        press={changeContext}
                                    />
                                </ScrollView>
                            ) : tab === 'Model' ? (
                                <ModelList
                                    picking
                                    rows={models}
                                    value={chosen}
                                    query={query}
                                    search={setQuery}
                                    refreshing={busy}
                                    choose={({ key }) => select(data?.models.find(item =>
                                        conversationKey(item.model, item.connectionId) === key) ?? null, key === chosen)}
                                    empty={error ? <></> : <Pending>{loadingModels}</Pending>}
                                    footer={data?.unavailable.map(({ connectionId, name, problem }) => (
                                        <View key={connectionId} style={{ paddingVertical: layout.gap }}>
                                            <T>{name}</T>
                                            <T kind="sub">{problem}</T>
                                        </View>
                                    ))}
                                />
                            ) : (
                                <>
                                    {options.length > 6 && (
                                        <Input
                                            label="Find a project"
                                            value={query}
                                            onChangeText={setQuery}
                                            clearButtonMode="while-editing"
                                        />
                                    )}
                                    {!error && !options.length && <Pending>Loading projects…</Pending>}
                                    <FlatList
                                        data={rows}
                                        keyboardShouldPersistTaps="handled"
                                        keyExtractor={(o) => o.key}
                                        renderItem={({ item: o }) => (
                                            <Row
                                                title={o.name}
                                                detail={o.info}
                                                active={o.chosen}
                                                tag={o.chosen ? 'Current' : undefined}
                                                press={busy ? undefined : o.apply}
                                            />
                                        )}
                                        ListEmptyComponent={query ? <T>No matches</T> : undefined}
                                    />
                                </>
                            )}
                        </>
                    ) : (
                        <FlatList
                            data={[0]}
                            renderItem={() => (
                                <View style={s.group}>
                                    <View style={s.row}>
                                        <Button
                                            title="Back to models"
                                            icon="‹"
                                            press={() => setSelected(undefined)}
                                            disabled={busy}
                                        />
                                        <View style={s.fill}>
                                            <T kind="name">{selected?.name || models[0]?.name}</T>
                                            <T kind="sub">Applies from the next run</T>
                                        </View>
                                    </View>
                                    {selected?.provider && <T kind="sub">{selected.provider}</T>}
                                    {!!actual?.reasoningEfforts?.length && (
                                        <>
                                            <T kind="name">Reasoning</T>
                                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                {[null, '', ...actual.reasoningEfforts].map((v) => (
                                                    <Button
                                                        key={v ?? 'follow'}
                                                        title={
                                                            v === null
                                                                ? thread.isYours ? 'Use default' : 'Follow bot'
                                                                : v || 'Model default'
                                                        }
                                                        active={effort === v}
                                                        press={() => setEffort(v)}
                                                    />
                                                ))}
                                            </View>
                                        </>
                                    )}
                                    {actual?.webSearch && (
                                        <>
                                            <T kind="name">Web search</T>
                                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                {[null, 'off', 'automatic', 'on'].map((v) => (
                                                    <Button
                                                        key={v ?? 'follow'}
                                                        title={
                                                            v
                                                                ? v[0].toUpperCase() + v.slice(1)
                                                                : thread.isYours ? 'Use default' : 'Follow bot'
                                                        }
                                                        active={search === v}
                                                        press={() => setSearch(v)}
                                                    />
                                                ))}
                                            </View>
                                        </>
                                    )}
                                    <Button
                                        title="Apply to this chat"
                                        primary
                                        disabled={busy}
                                        press={save}
                                    />
                                </View>
                            )}
                        />
                    )}
                    {busy && tab !== 'Export' && <Pending>Saving changes…</Pending>}
                    {!!error && (
                        <Problem
                            text={error}
                            retry={
                                selected === undefined && tab !== 'Context' && tab !== 'Export'
                                    ? () => refresh((v) => v + 1)
                                    : undefined
                            }
                        />
                    )}
                </View>
            </SafeAreaView>
        </ScreenModal>
    )
}
