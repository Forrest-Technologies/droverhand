import React, { useEffect, useState } from 'react'
import { Modal, SafeAreaView, ScrollView, View } from 'react-native'
import type { Bot, History, Request } from './client'
import { checkWork, isHandoff, type Handoff, type Work } from './richHistory'
import type { ActivityToolView } from './runDetail'
import { useTheme } from './theme'
import { Button, Icon, s, T } from './ui'
import AgentCardView from './AgentCard'

export function Delegation({ item, bots, request, thread, open }: {
    item: Handoff
    bots: Bot[]
    request: Request
    thread: string
    open: (target: Work) => void
}) {
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const [resolved, setTarget] = useState<Work>()
    const target = item.target ?? resolved
    const [checking, check] = useState(false)
    const [error, report] = useState('')
    const bot = bots.find(b => b.id === (target?.bot ?? item.bot))
    const title = item.from ? item.from + ' asked' : bot ? 'Asked ' + bot.name : 'Delegated work'
    const failed = item.outcome === 'failed'
    const state = failed ? 'Failed' : item.outcome === 'done' ? 'Replied' :
        item.outcome === 'stopped' ? 'Stopped' : item.outcome === 'waiting' ? 'Waiting' :
        item.outcome === 'running' ? 'Working' : 'Outcome unknown'
    async function findWork() {
        if (checking || !item.source || target) return
        check(true)
        report('')
        const { run, call } = item.source
        try {
            const log = await request<ActivityToolView[]>('activity', { thread, run, delegated: true })
            const tool = log.find(row => row.depth === 0 && row.toolCallId === call && isHandoff(row.toolName))
            if (!tool?.target || tool.target.thread === thread || (item.bot && item.bot !== tool.target.bot)) {
                if (!failed) report('There’s no work conversation to open.')
                return
            }
            setTarget(tool.target)
        } catch {
            report('Couldn’t check the delegated work.')
        } finally {
            check(false)
        }
    }
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <Button title={(expanded ? 'Hide details for ' : 'Show details for ') + title}
                style={{ alignItems: 'stretch', paddingHorizontal: 0 }} press={() => {
                    if (!expanded) void findWork()
                    expand(!expanded)
                }}>
                <View style={s.row}>
                    <View style={s.fill}><T kind="name">{title}</T></View>
                    <T kind="sub" color={failed ? c.error : c.delegation}>{state}</T>
                    <Icon name={expanded ? 'Shrink' : 'Expand'} color={c.sub} />
                </View>
                {!expanded && <T lines={2}>{item.answer || item.task}</T>}
            </Button>
            {expanded && (
                <>
                    <T kind="sub">Task</T>
                    <T select>{item.task}</T>
                    {!!item.answer && <>
                        <T kind="sub">{failed ? 'What went wrong' : 'Answer'}</T>
                        <T select>{item.answer}</T>
                    </>}
                    {item.cut && <T kind="sub">Open the delegated work to read the full answer.</T>}
                    {checking && <T kind="sub">Checking delegated work…</T>}
                    {!!error && <View accessibilityRole="alert"><T color={c.error}>{error}</T></View>}
                    {!!error && <Button title="Check again" press={findWork} />}
                    {target && <Button title="Open delegated work" press={() => open(target)}
                        style={[s.row, { backgroundColor: c.card }]}>
                        <T kind="name" color={c.intent}>Open delegated work</T>
                        <Icon name="Next" color={c.intent} />
                    </Button>}
                </>
            )}
        </View>
    )
}

export function DelegatedWork({ request, target, close, bot }: {
    request: Request; target: Work; close: () => void; bot?: Bot
}) {
    const c = useTheme()
    const [history, show] = useState<History>()
    const [error, report] = useState('')
    const [revision, refresh] = useState(0)
    const [before, page] = useState<string>()
    const [loading, wait] = useState(true)
    useEffect(() => {
        let current = true
        wait(true)
        report('')
        request<History>('history', { thread: target.thread, delegated: true, before })
            .then(result => {
                if (current) show(checkWork(target, result))
            })
            .catch(reason => {
                if (!current) return
                show(undefined)
                report(reason?.status === 403 || reason?.status === 404
                    ? 'This work is unavailable. Return to the conversation.'
                    : 'Couldn’t open the work. Try again.')
            })
            .finally(() => { if (current) wait(false) })
        return () => { current = false }
    }, [request, target, before, revision])
    const messages = history?.messages.filter(m => !m.withheld &&
        (m.text || m.tools.length || m.files.length || m.cards?.length || m.handoffs?.length))
    return (
        <Modal visible onRequestClose={close} presentationStyle="pageSheet">
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title="Close delegated work" icon="×" press={close} />
                    <View style={s.fill}>
                        <T kind="name" lines={2}>{bot?.name ?? 'Delegated work'}</T>
                        <T kind="sub">Read only</T>
                    </View>
                    <Button title="Reload delegated work" icon="↻" disabled={loading}
                        press={() => refresh(n => n + 1)} />
                </View>
                <ScrollView key={before} contentContainerStyle={s.page}>
                    {loading ? <T>Loading delegated work…</T> : error ?
                        <View accessibilityRole="alert"><T color={c.error}>{error}</T></View> : <>
                        {history?.hasEarlier && <Button title="Earlier work" press={() => page(history.messages[0]?.id)} />}
                        {!messages?.length && <T>No messages yet. Reload the work to check again.</T>}
                        {messages?.map(message => (
                            <View key={message.id} style={s.group}>
                                <T kind="sub">{message.role === 'user' ? 'Task' : bot?.name ?? 'Bot'}</T>
                                {!!message.text && <T select>{message.text}</T>}
                                {message.files.map(file => <T key={file.id} select>{file.name}</T>)}
                                {message.tools.map((tool, i) => <T key={i} kind="mono" select>{tool}</T>)}
                                {message.cards?.map(card => <AgentCardView key={card.toolCallId} card={card} />)}
                                {message.handoffs?.map((work, i) => (
                                    <View key={i} style={s.group}>
                                        <T kind="sub">Delegated task</T>
                                        <T select>{work.task}</T>
                                        {!!work.answer && <T select>{work.answer}</T>}
                                    </View>
                                ))}
                            </View>
                        ))}
                        {!!before && <Button title="Latest work" press={() => page(undefined)} />}
                    </>}
                </ScrollView>
            </SafeAreaView>
        </Modal>
    )
}
