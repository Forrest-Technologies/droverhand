import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { openExternal } from './bridge'
import type { Bot, Request } from './client'
import { Choices, useOptions } from './EditorChoices'
import { changedGrants, grantDraft } from './gitAccessDraft'
import type {
    BotGitAccess, GitAccount, GitHostSummary, GitOverview, GitRepository, GitSignInProgress, GitSignInStarted, GitTokenChecked,
} from './gitConnections'
import { RemoveService, ServiceScreen, type ServiceProps, useServiceAction } from './ServiceScreen'
import { Button, Input, Problem, Row, T, s } from './ui'

const tokenScope = 'Bots get every permission and repository this token allows. Limit access at the host before sharing it.'
const privateScope = 'Only the person who connected this token can manage it. It works only in their runs.'

type DetailProps = { request: Request; space: string; back: () => void }

export default function GitAccounts(props: ServiceProps) {
    return props.manage ? <AccountList {...props} /> : <BotAccess {...props} />
}

function BotAccess({ request, space, tabs }: ServiceProps) {
    const crew = useOptions<Bot[]>(request, 'bots', {})
    const [bot, choose] = useState('')
    const access = useOptions<BotGitAccess[]>(request, 'botGitAccess', bot ? { bot } : null)
    return (
        <ServiceScreen {...{ space, tabs }} refresh={() => { choose(''); crew.refresh() }}>
            <T kind="chatName">Git access in your runs</T>
            <T kind="sub">Ask a space owner or admin to change repository access.</T>
            {crew.notice}
            {crew.data?.length === 0 && <T>There are no bots in this space.</T>}
            {!!crew.data?.length && <Choices title="Bot" value={bot} disabled={false} choose={choose}
                items={crew.data.map(item => ({ value: item.id, label: item.name, detail: item.handle }))} />}
            <GitAccessRows access={access} />
        </ServiceScreen>
    )
}

export function GitAccessRows({ access }: { access: ReturnType<typeof useOptions<BotGitAccess[]>> }) {
    return (
        <>
            {access.notice}
            {access.data?.length === 0 && <T>This bot has no Git access in your runs.</T>}
            {access.data?.map((item, index) => <View key={index} style={s.group}>
                <T kind="name">{item.hostName} / {item.login}</T>
                <T>{item.access === 'read' ? 'Read only' : 'Read and write'}</T>
                {item.repositories.length ? <T kind="mono" select>{item.repositories.join(', ')}</T>
                    : <T>All repositories the credential can reach</T>}
            </View>)}
        </>
    )
}

function AccountList({ request, space, tabs }: ServiceProps) {
    const list = useOptions<GitOverview>(request, 'gitOverview', {})
    const [host, add] = useState<GitHostSummary>()
    const [account, select] = useState<GitAccount>()
    const data = list.data
    function back() {
        add(undefined)
        select(undefined)
        list.refresh()
    }
    if (account) return <Access {...{ account, request, space, back }} />
    if (host && data) return <SignIn {...{ host, request, space, back }} privateToken={data.personalAccessIsPrivate}
        connected={item => { add(undefined); select(item) }} />
    return (
        <ServiceScreen {...{ space, tabs }} refresh={list.refresh}>
            <T kind="chatName">Git accounts</T>
            {list.loading ? <T>Loading Git accounts…</T> : !data &&
                <Problem text="Couldn’t load Git accounts. Check your connection and try again." retry={list.refresh} />}
            {data && <>
                {!data.accounts.length && <T>Connect an account, then choose which bots can use its repositories.</T>}
                {data.accounts.map(item => (
                    <Row key={item.id} title={item.label || item.login} tag={item.isPersonal ? 'Private' : 'Space'}
                        detail={[item.label && item.login, item.hostName, item.connectedBy].filter(Boolean).join(' — ')}
                        press={() => select(item)} />
                ))}
                {!data.hosts.length && <T>Ask the server operator to configure a Git host.</T>}
                {data.hosts.map(item => (
                    <Button key={item.kind} title={'Connect ' + item.displayName}
                        primary={data.hosts.length === 1} press={() => add(item)} />
                ))}
            </>}
        </ServiceScreen>
    )
}

function SignIn({ host, request, space, back, privateToken, connected }: DetailProps & {
    host: GitHostSummary
    privateToken: boolean
    connected: (item: GitAccount) => void
}) {
    const [usingToken, setUsingToken] = useState(!!host.setupProblem && host.acceptsPersonalAccess)
    const [token, enter] = useState('')
    const [label, name] = useState('')
    const [attempt, start] = useState<GitSignInStarted>()
    const [found, show] = useState<GitTokenChecked>()
    const { run, feedback, busy, report } = useServiceAction()
    useEffect(() => {
        if (!attempt) return
        let current = true
        const { attemptId, intervalSeconds } = attempt
        let timer = setTimeout(check, intervalSeconds * 1000)
        async function check() {
            try {
                const result = await request<GitSignInProgress>('checkGitSignIn', { attemptId })
                if (!current) return
                if (result.state === 'waiting') {
                    timer = setTimeout(check, intervalSeconds * 1000)
                    return
                }
                start(undefined)
                if (result.state === 'done') show({ attemptId, accounts: result.accounts })
                else report('Sign-in expired or was declined. Start again when ready.')
            } catch {
                if (!current) return
                start(undefined)
                report('Couldn’t check sign-in. Check your connection and start again.')
            }
        }
        return () => {
            current = false
            clearTimeout(timer)
        }
    }, [request, attempt, report])

    function open(address: string | null) {
        if (!address) return
        void openExternal(address).catch(() => report('Couldn’t open the page. Copy the address into your browser.'))
    }
    function checkToken() {
        enter('')
        void run('Checking token…', () => request<GitTokenChecked>('checkGitToken', { host: host.kind, token }),
            show, 'Couldn’t verify the token. Check its permissions and try again.')
    }
    function connect(accountId: string) {
        void run('Connecting account…', () => request<GitAccount>('connectGitAccount', {
            accountId, attemptId: found?.attemptId, label: usingToken ? label : null,
        }), connected, 'Couldn’t connect the account. Go back and start again.')
    }
    return (
        <ServiceScreen space={space} title={host.displayName} back={busy && found ? undefined : back}>
            <T kind="mono" one>{host.gitHost}</T>
            {usingToken && <>
                <T>{privateToken ? 'This token works only in your runs. Space admins can see the account and label.'
                    : 'This space shares the token. Any person’s run can use it through a bot with access.'}</T>
                <T kind="sub">{tokenScope}</T>
            </>}
            {feedback}
            {found ? <>
                <T kind="name">Choose an account</T>
                <T kind="sub">No bot gets access until you grant it.</T>
                {usingToken && <Input label="Token label (optional)" value={label} onChangeText={name}
                    maxLength={60} editable={!busy} />}
                {!found.accounts.length && <T>No accounts found. Check access at the host and start again.</T>}
                {found.accounts.map(item => item.connected
                    ? <Row key={item.id} title={item.login} tag="Connected" />
                    : <Button key={item.id} title={'Connect ' + item.login} disabled={busy}
                        press={() => connect(item.id)} />)}
            </> : attempt ? <>
                <T>Enter this code on the host’s sign-in page. Keep the code private.</T>
                <T kind="title" select>{attempt.userCode}</T>
                <T kind="mono" select>{attempt.verificationAddress}</T>
                <Button title="Open sign-in page" primary press={() => open(attempt.verificationAddress)} />
                <T kind="sub">Waiting for approval until {new Date(attempt.expiresAt).toLocaleTimeString()}. Going back stops checking.</T>
            </> : <>
                {!!host.setupProblem && <T>{host.setupProblem}</T>}
                {usingToken ? <>
                    <Input label="Personal access token" value={token} onChangeText={enter} editable={!busy}
                        secureTextEntry autoComplete="off" autoCapitalize="none" autoCorrect={false} />
                    <Button title="Check token" primary disabled={busy || !token.trim()} press={checkToken} />
                    {!host.setupProblem && <Button title="Use sign-in" disabled={busy}
                        press={() => { enter(''); report(''); setUsingToken(false) }} />}
                </> : <>
                    {!host.setupProblem && <Button title="Start sign-in" primary disabled={busy}
                        press={() => run('Starting sign-in…', () => request<GitSignInStarted>('startGitSignIn', { host: host.kind }),
                            start, 'Couldn’t start sign-in. Check host setup and try again.')} />}
                    {host.installAddress && <Button title="Install the host app" disabled={busy}
                        press={() => open(host.installAddress)} />}
                    {host.acceptsPersonalAccess && <Button title="Use a token" disabled={busy}
                        press={() => { report(''); setUsingToken(true) }} />}
                </>}
            </>}
        </ServiceScreen>
    )
}

function Access({ account, request, space, back }: DetailProps & { account: GitAccount }) {
    const [saved, set] = useState(account)
    const [edit, change] = useState(false)
    const [inspect, view] = useState(false)
    const { run, busy, feedback } = useServiceAction()
    const token = saved.usesPersonalAccess
    if (edit) return <EditGrant space={space} request={request} account={saved} back={() => change(false)}
        saved={item => { set(item); change(false) }} />
    return (
        <ServiceScreen space={space} title={saved.label || saved.login} back={busy ? undefined : back}>
            <T kind="mono" one>{saved.hostName}/{saved.login}</T>
            {!!saved.connectedBy && <T kind="sub">Connected by {saved.connectedBy}</T>}
            {token && <>
                <T>{saved.isPersonal ? privateScope : 'Bots can use this token in anyone’s runs.'}</T>
                <T kind="sub">{tokenScope}</T>
                <Button title={inspect ? 'Hide repositories' : 'Check token repositories'} disabled={busy}
                    press={() => view(!inspect)} />
                {inspect && <TokenRepositories request={request} accountId={saved.id} />}
            </>}
            <T kind="chatName">Bot access</T>
            {!saved.bots.length && <T>No bots have access.</T>}
            {saved.bots.map(bot => <View key={bot.botId}>
                <T kind="name">{bot.botName}</T>
                <T>{token ? 'Full token access' : bot.access === 'read' ? 'Read only' : 'Read and write'}</T>
                {!token && (bot.repositories.length ? <T kind="mono" select>{bot.repositories.join(', ')}</T>
                    : <T>All repositories</T>)}
            </View>)}
            <Button title="Edit bot access" primary disabled={busy} press={() => change(true)} />
            {feedback}
            <RemoveService title="Disconnect account" disabled={busy}
                warning={'Disconnect ' + saved.login + '? All bots lose access through this account.'}
                remove={() => run('Disconnecting…', () => request('disconnectGitAccount', { accountId: saved.id }),
                    back, 'Couldn’t disconnect. Check account ownership and reload.')} />
        </ServiceScreen>
    )
}

function TokenRepositories({ request, accountId }: { request: Request; accountId: string }) {
    const list = useOptions<GitRepository[]>(request, 'gitRepositories', { accountId })
    const [query, search] = useState('')
    const [limit, more] = useState(10)
    const rows = list.data?.filter(repo => repo.name.toLowerCase().includes(query.trim().toLowerCase()))
    if (!rows) return list.loading ? <T>Checking repositories…</T>
        : <Problem text="Couldn’t list repositories. Check token ownership and host permissions." retry={list.refresh} />
    return <>
        {list.data && list.data.length > 10 && <Input label="Filter repositories" value={query}
            onChangeText={value => { search(value); more(10) }} />}
        {!rows.length && <T>{query ? 'No matches. Change the filter.' : 'The host returned no repositories.'}</T>}
        {rows.slice(0, limit).map(repo => <Row key={repo.name} title={repo.name} tag={repo.isPrivate ? 'Private' : 'Public'} />)}
        {rows.length > limit && <Button title="Show more repositories" press={() => more(limit + 10)} />}
    </>
}

function EditGrant({ request, account, space, back, saved }: DetailProps & {
    account: GitAccount
    saved: (value: GitAccount) => void
}) {
    const [draft, set] = useState(() => grantDraft(account, ''))
    const [review, confirm] = useState(false)
    const { feedback, run, busy, active } = useServiceAction()
    const crew = useOptions<Bot[]>(request, 'bots', {})
    const token = account.usesPersonalAccess
    const enabled = draft.access !== 'off'
    const picking = !token && enabled && !draft.all
    const list = useOptions<GitRepository[]>(request, 'gitRepositories', picking ? { accountId: account.id } : null)
    const bot = crew.data?.find(item => item.id === draft.botId)
    const bots = changedGrants(account, draft)
    const names = new Map<string, boolean | undefined>(list.data?.map(item => [item.name.toLowerCase(), item.isPrivate]))
    for (const name of draft.repositories) if (!names.has(name)) names.set(name, undefined)
    async function submit() {
        if (!bots || !bot) return
        // Recheck the whole list before replacing it so we don't undo another admin's edits.
        const latest = await request<GitOverview>('gitOverview')
        const found = latest.accounts.find(item => item.id === account.id)
        if (!active.current || !found || JSON.stringify(found.bots) !== JSON.stringify(account.bots)) {
            throw new Error('Account changed.')
        }
        return request<GitAccount>('setGitAccess', { accountId: account.id, bots })
    }
    return (
        <ServiceScreen space={space} title={'Access to ' + account.login} back={busy ? undefined : back}>
            {feedback}
            {review && bot && bots ? <>
                <T kind="chatName">{bot.name}</T>
                <T>{!enabled ? 'Revoke access to this account?' : token ? tokenScope
                    : draft.access === 'read' ? 'Allow reading only?' : 'Allow reading, pushing changes and opening pull requests?'}</T>
                {enabled && !token && (draft.all ? <T>All current and future repositories the account can reach.</T>
                    : <T kind="mono" select>{draft.repositories.join(', ')}</T>)}
                <Button title={enabled ? 'Save access' : 'Revoke access'} primary disabled={busy}
                    press={() => run('Saving access…', submit, item => { if (item) saved(item) },
                        'Couldn’t save access. Reload the account and check permissions before trying again.')} />
                <Button title="Keep editing" disabled={busy} press={() => confirm(false)} />
            </> : <>
                {crew.notice}
                {crew.data?.length === 0 && <T>Create a bot in Crew before granting access.</T>}
                {!!crew.data?.length && <Choices title="Bot" value={draft.botId} disabled={busy}
                    items={crew.data.map(item => ({ value: item.id, label: item.name, detail: item.handle }))}
                    choose={id => set(grantDraft(account, id))} />}
                {bot && <>
                    {token && <T>{tokenScope}</T>}
                    <Choices title="Permissions" value={draft.access} disabled={busy}
                        items={[{ value: 'off', label: 'No access' },
                            ...(token ? [] : [{ value: 'read', label: 'Read only' }]),
                            { value: 'write', label: token ? 'Full token access' : 'Read and write' }]}
                        choose={value => set({ ...draft, access: value === 'write' ? 'write' : value === 'read' ? 'read' : 'off' })} />
                    {enabled && !token && <Choices title="Repository access" value={draft.all ? 'all' : 'selected'}
                        items={[{ value: 'selected', label: 'Selected repositories' },
                            { value: 'all', label: 'All current and future repositories' }]}
                        disabled={busy} choose={value => set({ ...draft, all: value === 'all' })} />}
                    {picking && <>
                        {list.loading ? <T>Loading repositories…</T> : !list.data &&
                            <Problem text="Couldn’t list repositories. Check host permissions and try again." retry={list.refresh} />}
                        {list.data && !names.size && <T>The host returned no repositories. Check the host app’s access.</T>}
                        {!!names.size && <Choices title="Repositories" value={draft.repositories} disabled={busy}
                            items={Array.from(names, ([value, privacy]) => ({
                                value, label: value, detail: privacy === undefined ? 'Previously selected' : privacy ? 'Private' : 'Public',
                            }))}
                            choose={name => set({ ...draft, repositories: draft.repositories.includes(name)
                                ? draft.repositories.filter(item => item !== name) : [...draft.repositories, name] })} />}
                    </>}
                    <Button title="Review access" primary disabled={!bots} press={() => confirm(true)} />
                </>}
            </>}
        </ServiceScreen>
    )
}
