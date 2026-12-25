import React, { useState } from 'react'
import { ScrollView, View } from 'react-native'
import type { Request, Thread } from './client'
import { failure } from './client'
import { Select } from './KnowledgePieces'
import type { PageDetail } from './pages'
import Copy from './Copy'
import Reply from './Reply'
import { layout, useTheme } from './theme'
import { timestamp } from './timestamp'
import { Button, Problem, T, s } from './ui'

type Props = {
    page: PageDetail
    request: Request
    origin: string
    back: () => void
    openChat: (thread: Thread) => void
    changed: (page: PageDetail) => void
}

/** One kept page, full screen: the document or board, Refresh, Ask, and the page menu. */
export default function PageView({ page, request, origin, back, openChat, changed }: Props) {
    const c = useTheme()
    const [busy, setBusy] = useState('')
    const [error, setError] = useState('')
    const [menu, setMenu] = useState(false)
    const figures = page.body.figures ?? []

    async function run(label: string, work: () => Promise<void>) {
        setBusy(label)
        setError('')
        try {
            await work()
        } catch (problem) {
            setError(failure(problem))
        } finally {
            setBusy('')
        }
    }

    return (
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{
            padding: layout.space, gap: layout.inset, width: '100%', maxWidth: layout.split + 2 * layout.space,
        }}>
            <View style={[s.row, { alignItems: 'flex-start' }]}>
                <Button title="Pages" icon="‹" press={back} />
                <View style={[s.fill, { paddingVertical: layout.gap }]}>
                    <T kind="title">{page.title}</T>
                    <T kind="sub">{page.botName}</T>
                    <T kind="sub">{page.kind === 'board' ? 'Board' : 'Document'}</T>
                    <T kind="sub">{timestamp(page.changedAt, Date.now())}</T>
                </View>
            </View>
            {error ? <Problem text={error} /> : null}
            {page.refreshNote ? <T kind="sub">{page.refreshNote}</T> : null}
            {page.kind === 'board' ? (
                <View style={{ gap: layout.gap }}>
                    {page.body.text ? <T>{page.body.text}</T> : null}
                    {figures.map(figure => (
                        <View key={figure.label} style={{ gap: layout.small, paddingVertical: layout.gap, borderBottomWidth: 1, borderColor: c.line }}>
                            <T kind="sub">{figure.label}</T>
                            <T kind="title">{figure.value}</T>
                            {figure.state ? <T kind="sub">{figure.state}</T> : null}
                        </View>
                    ))}
                </View>
            ) : (
                <Reply format copy text={page.body.text ?? ''} />
            )}
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: layout.small }}>
                {page.kind === 'board' ? (
                    <Button primary title={busy === 'refresh' ? 'Refreshing' : 'Refresh'} disabled={!!busy} press={() => void run('refresh', async () => {
                        changed(await request<PageDetail>('refreshPage', { page: page.id }))
                    })} />
                ) : null}
                <Button primary={page.kind !== 'board'} title={busy === 'ask' ? 'Opening' : 'Ask'} disabled={!!busy} press={() => void run('ask', async () => {
                    const opened = await request<{ threadId: string }>('askPage', { page: page.id })
                    const thread = await request<Thread>('thread', { thread: opened.threadId })
                    openChat(thread)
                })} />
                <Button title="More" press={() => setMenu(!menu)} />
            </View>
            {menu ? (
                <View style={{ gap: layout.small }}>
                    <Button title="Open conversation" press={() => void run('chat', async () => {
                        openChat(await request<Thread>('thread', { thread: page.threadId }))
                    })} />
                    {page.versions.length > 1 ? (
                        <Select
                            title="Earlier versions"
                            value={String(page.version)}
                            choices={page.versions.map(item => ({
                                id: String(item.version),
                                name: item.version === page.versions[0]?.version ? 'Latest' : `Version ${item.version}`,
                            }))}
                            choose={id => void run('version', async () => {
                                changed(await request<PageDetail>('page', { page: page.id, version: Number(id) }))
                            })}
                        />
                    ) : null}
                    <Copy text={`${origin.replace(/\/$/, '')}/pages/${page.id}`} label="Copy link" showOnFailure />
                    <Button
                        title={page.kept ? 'Stop keeping' : 'Keep this page'}
                        press={() => void run('keep', async () => {
                            changed(await request<PageDetail>('keepPage', { page: page.id, kept: !page.kept }))
                        })}
                    />
                </View>
            ) : null}
        </ScrollView>
    )
}
