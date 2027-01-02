import React, { useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { failure, type Bot, type Request } from './client'
import { Choices, useOptions } from './EditorChoices'
import type { GitOverview, GitRepository } from './gitConnections'
import { Sheet } from './KnowledgePieces'
import { useTheme } from './theme'
import { Button, Problem, T, s } from './ui'

type Source = { id: string; name: string; finishMerge: boolean; reviewBotId: string | null; automationEnabled?: boolean }
type Activity = {
    id: string; sourceId: string; kind: string; key: string; head: string
    confirmed: boolean; card: number | null; followup: number | null; confirmable?: boolean
}
type Feed = { installed: { accountId: string; name: string }[]; sources: Source[]; activity: Activity[] }
type Props = { bots: Bot[]; project: string; request: Request; manage: boolean; close: () => void; eventId?: string }

export default function BoardRepositories({ project, request, manage, close, bots, eventId }: Props) {
    const feed = useOptions<Feed>(request, 'boardRepositories', eventId ? { project, eventId } : { project })
    const accounts = useOptions<GitOverview>(request, 'gitOverview', manage ? {} : null)
    const shared = accounts.data?.accounts.filter(a => !a.isPersonal && !a.usesPersonalAccess)
    const [accountId, select] = useState('')
    const installed = feed.data?.installed ?? []
    const managed = installed.find(item => item.accountId === accountId)
    const [repository, choose] = useState('')
    const [reviewBotId, review] = useState('')
    const eligible = shared?.find(account => account.id === accountId)?.bots.filter(access =>
        bots.some(bot => bot.id === access.botId) &&
        (!access.repositories.length || access.repositories.includes(repository.toLowerCase()))) ?? []
    const [finishMerge, finish] = useState(false)
    const list = useOptions<GitRepository[]>(request, 'gitRepositories', accountId && !managed && !!feed.data ? { accountId } : null)
    const [remove, confirm] = useState<Source>()
    const [error, report] = useState('')
    const [busy, wait] = useState(false)
    const c = useTheme()
    const scroller = useRef<React.ComponentRef<typeof ScrollView>>(null)
    async function write(action: string, args: Record<string, unknown>) {
        if (busy) return
        wait(true)
        report('')
        try {
            await request(action, { project, ...args })
            confirm(undefined)
            select('')
            choose('')
            finish(false)
            review('')
            feed.refresh()
        } catch (reason) {
            report(failure(reason))
        } finally { wait(false) }
    }
    return <Sheet title="Repositories" busy={busy} close={close}>
        <ScrollView ref={scroller} keyboardShouldPersistTaps="handled" contentContainerStyle={[s.inset, s.workspace]}>
            {!!error && <Problem text={error} />}
            {feed.notice}
            {remove ? <>
                <T>Disconnect {remove.name} and remove its activity and links? Cards will stay on the board.</T>
                <Button title="Keep repository" disabled={busy} press={() => confirm(undefined)} />
                <Button title="Disconnect repository" destructive disabled={busy}
                    press={() => write('removeBoardRepository', { source: remove.id })} />
            </> : feed.data && <>
                {!feed.data.sources.length && <T>No repositories connected.</T>}
                {feed.data.sources.map(source => <View key={source.id} style={s.group}>
                    <T kind="name">{source.name}</T>
                    <T kind="sub">{source.automationEnabled === false ? 'Automation is paused.' : source.finishMerge ? 'Confirmed merges finish reviewed cards.' : 'Members finish cards.'}</T>
                    {!!source.reviewBotId &&
                        <T>New pull requests go to {bots.find(b => b.id === source.reviewBotId)?.name ?? 'the assigned bot'} for review.</T>}
                    {manage && source.automationEnabled === false &&
                        <Button title={'Enable automation for ' + source.name} disabled={busy}
                            press={() => write('enableBoardRepository', { source: source.id, body: { finishMerge: false, reviewBotId: null } })} />}
                    {manage && <Button title={'Disconnect ' + source.name} disabled={busy} destructive press={() => confirm(source)} />}
                </View>)}
                {manage && <>
                    {accounts.notice}
                    {shared && !shared.length && !installed.length && <T>Connect a shared app in Git accounts to add a repository.</T>}
                    {!!installed.length && <Choices title="Server repositories" disabled={busy} value={accountId}
                        items={installed.map(item => ({ label: item.name, value: item.accountId }))}
                        choose={id => {
                            const item = installed.find(entry => entry.accountId === id)
                            if (!item) return
                            report('')
                            select(id)
                            choose(item.name.split('/').pop() ?? '')
                            finish(false)
                            review('')
                        }} />}
                    {!!shared?.length && <Choices title="Shared account" disabled={busy} value={accountId}
                        items={shared.map(a => ({ label: a.login, value: a.id, detail: a.hostName }))}
                        choose={id => { select(id); choose(''); finish(false); review(''); report('') }} />}
                    {list.notice}
                    {list.data && !list.data.length && <T>This installation has no repositories.</T>}
                    {!!list.data?.length && <Choices title="Repository" disabled={busy} value={repository} choose={id => { choose(id); review('') }}
                        items={list.data.map(r => ({ label: r.name, value: r.name }))} />}
                    {!!repository && <>
                        {!!managed && <T>This installation shares activity only. It grants no Git access to bots.</T>}
                        <T>Every space member will see repository activity and card links.</T>
                        <Choices title="After a confirmed merge" disabled={busy} value={finishMerge ? 'finish' : 'keep'}
                            items={[{ label: 'Leave the card working', value: 'keep' }, { label: 'Finish the card', value: 'finish' }]}
                            choose={v => finish(v === 'finish')} />
                        {!!eligible.length && <Choices title="Review new pull requests" disabled={busy} value={reviewBotId}
                            choose={review} items={[{ value: '', label: 'Leave off' },
                                ...eligible.map(g => ({ value: g.botId, label: g.botName }))]} />}
                        {!!reviewBotId && <T>Each new pull request starts a private review of its metadata.
                            You approve each write. Disconnect to stop future reviews.</T>}
                        <Button title="Connect repository" primary disabled={busy}
                            press={() => write('connectBoardRepository', { body: { accountId, repository, finishMerge, reviewBotId: reviewBotId || null } })} />
                    </>}
                </>}
                {feed.data.activity.map(event => {
                    const source = feed.data?.sources.find(item => item.id === event.sourceId)
                    const pull = ['open', 'closed', 'merged'].includes(event.kind)
                    const focused = event.id === eventId
                    return <View key={event.id} style={s.group} onLayout={focused ? layout => {
                        scroller.current?.scrollTo({ y: layout.nativeEvent.layout.y, animated: false })
                    } : undefined}>
                        <T kind="name" color={focused ? c.warning : undefined}>{source?.name}</T>
                        <T>{pull ? 'Pull request #' + event.key + ' is ' : ''}{event.kind} at {event.head.slice(0, 10)}</T>
                        {!!event.card && <T>{event.confirmed ? 'Confirmed' : 'Related'} card P-{event.card}</T>}
                        {!!event.followup && <T>Follow-up P-{event.followup}</T>}
                        {event.confirmable &&
                            <Button title={'Link pull request #' + event.key + ' to P-' + event.card} disabled={busy}
                                press={() => write('confirmBoardPull', { source: event.sourceId, event: event.id })} />}
                    </View>
                })}
            </>}
        </ScrollView>
    </Sheet>
}
