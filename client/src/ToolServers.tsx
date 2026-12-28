import SectionPane from './SectionPane'
import ConnectionReview from './ConnectionReview'
import React, { useEffect, useRef, useState } from 'react'
import { FlatList, Platform, ScrollView, useWindowDimensions, View } from 'react-native'
import Tools from './Tools'
import { useEditorExit, type Guard } from './useEditorExit'
import { Confirmation } from './AutomationControls'
import { AccessSummary, ConnectionAccess, useConnectionAccess } from './ConnectionAccess'
import { failure, type Bot, type Request } from './client'
import { openExternal, useBackAction } from './bridge'
import DefinitionComparison, { ConfirmDefinition } from './DefinitionComparison'
import { FocusTarget, Pending } from './Feedback'
import { useOptions } from './EditorChoices'
import { feedback as layout, useTheme } from './theme'
import { Button, Icon, Input, Problem, Row, T, s } from './ui'
import ToolConnectionEditor, { protocols } from './ToolConnectionEditor'
import {
    pastedReturn, pasteProblem, SignInRefused, type CatalogTool, type Discovery, type SignInStart, type ToolServer,
} from './toolConnections'
import ConnectCard from './ConnectCard'
import OpenApiAdd from './OpenApiAdd'
import { readCatalog, type CatalogEntry } from './toolCatalog'
import { listenForToolReturn, openToolSignIn } from './toolReturn'

type Props = {
    beforeLeave?: Guard
    request: Request
    space: string
    manage: boolean
    tabs: React.ReactNode
}

function status(server: ToolServer) {
    if (server.status === 'disabled') return 'Disabled'
    if (server.signIn === 'needs_sign_in') return 'Sign-in needed'
    if (server.signIn === 'needs_reconnect') return 'Sign in again'
    if (server.status === 'failed') return 'Discovery failed'
    return server.status === 'ready' ? 'Connected' : 'Not checked yet'
}

function toolStatus(tool: CatalogTool) {
    if (tool.state === 'missing') return 'No longer listed'
    if (tool.needsReview) return 'Needs review'
    return tool.state === 'available' ? 'Available' : tool.state.replaceAll('_', ' ')
}

type Confirm = 'remove' | 'signOut' | 'review'
const discoveryLabel = 'Discovering tools…'
const acceptanceLabel = 'Accepting change…'
const prompts = {
    remove: 'Remove this connection from the space? This deletes its tools, grants and saved credentials for everyone.',
    signOut: 'Remove your sign-in? Bots will lose access to this account until you sign in again.',
}

export default function ToolServers({ beforeLeave, request, space, manage, tabs }: Props) {
    const c = useTheme()
    const { height, fontScale } = useWindowDimensions()
    const pinned = height / fontScale >= layout.footerRoom
    const list = useOptions<ToolServer[]>(request, 'toolConnections', { view: 'editor' })
    const [server, select] = useState<ToolServer>()
    const [editing, edit] = useState<'add' | 'edit' | 'header' | 'api' | 'operations'>()
    const [discovered, setTools] = useState<Discovery>()
    const catalog = useOptions<CatalogTool[]>(request, 'connectionTools',
        server && !discovered ? { connection: server.id, view: 'editor' } : null)
    const [tool, inspect] = useState<CatalogTool>()
    const [choosing, choose] = useState(false)
    const [bot, assign] = useState<Bot>()
    const [botQuery, findBot] = useState('')
    const crew = useOptions<Bot[]>(request, 'bots', choosing && manage ? {} : null)
    const [query, search] = useState('')
    const [browse, setBrowse] = useState<boolean>()
    const [catalogQuery, findCatalog] = useState('')
    const [connecting, setConnecting] = useState<string>()
    const [browseBusy, setBrowseBusy] = useState('')
    const readyCatalog = useOptions<CatalogEntry[]>(request, 'toolCatalog', !server ? { q: catalogQuery } : null)
    const showBrowse = browse ?? (!list.loading && !list.data?.length)
    const browsing = useRef(false)
    browsing.current = showBrowse && !server && !editing
    const [problem, report] = useState('')
    const [message, notify] = useState('')
    const [confirm, ask] = useState<Confirm>()
    const [redirect, setRedirect] = useState<Exclude<SignInStart, { step: 'connected' }>>()
    const [opened, setOpened] = useState(false)
    const [returned, enterReturned] = useState('')
    const [busy, work] = useState('')
    const discovering = busy === discoveryLabel
    const accepting = busy === acceptanceLabel
    const pending = useRef(false)
    const attempt = useRef(0)
    const mounted = useRef(true)
    useEffect(() => {
        mounted.current = true
        return () => { mounted.current = false }
    }, [])

    const all = discovered?.tools ?? catalog.data
    const needsSignIn = (server?.authKind === 'oauth' || server?.authKind === 'header') && server.signIn !== 'signed_in'
    const ready = server?.status === 'ready' && !discovered?.failed && !needsSignIn && !!all?.some(t => t.state === 'available')
    const showAccess = manage && !tool && editing !== 'header' && (editing === 'add' || ready)
    const access = useConnectionAccess(request, showAccess, server?.id, ready ? all : undefined)
    const [edited, setEdited] = useState(false)
    const dirty = edited || !!access.drafts.length || !!access.picked.length
    const [discarding, prompt] = useState(false)
    const [savingEditor, setSavingEditor] = useState(false)
    const fallback = useRef<Guard['current']>(null)
    const savingAccess = access.saving || savingEditor
    const { leave, discard } = useEditorExit((dirty || savingAccess) && beforeLeave ? beforeLeave : fallback,
        dirty, savingAccess, () => { prompt(false); access.reset() }, () => prompt(true))
    const discardPrompt = discarding && <Confirmation title="Discard this draft?"
        summary={edited ? 'Your connection changes haven’t been saved.' : 'Your bot access choices haven’t been saved.'} action="Discard draft" danger busy={false}
        cancel={() => prompt(false)} confirm={discard} />
    const locked = !!access.drafts.length || access.saving || (ready && access.loadingPicks)
    function clear() {
        attempt.current++
        ask(undefined)
        report('')
        notify('')
        setRedirect(undefined)
        setOpened(false)
        enterReturned('')
    }
    function back() {
        if (pending.current) return
        if (choosing) {
            choose(false)
            findBot('')
            return
        }
        const stay = confirm || redirect
        clear()
        if (stay) return
        if (tool) inspect(undefined)
        else leave(backToList)
    }
    useBackAction(!!server && !editing && !bot, back)

    function showDiscovery(result: Discovery, keepQuery = false) {
        select(result.connection)
        setTools(result)
        if (!keepQuery) search('')
        if (result.failed && result.connection.status !== 'failed' && !result.connection.signIn?.startsWith('needs_')) {
            report('Couldn’t discover tools. Check the address and authentication, then try again.')
        } else if (!result.failed && result.tools.length) {
            notify('Tools updated.')
        }
    }

    async function connectReady(entry: CatalogEntry) {
        if (entry.auth === 'header') {
            setConnecting(entry.id)
            return
        }
        if (browseBusy) return
        setBrowseBusy(entry.host ? `Connecting to ${entry.host}.` : 'Connecting…')
        report('')
        try {
            const result = await request<Discovery>('connectToolCatalog', { entry: entry.id })
            if (result.connection.authKind === 'oauth') {
                const start = await request<SignInStart>('beginToolSignIn', {
                    connection: result.connection.id,
                    native: Platform.OS !== 'web',
                })
                if (start.step === 'redirect') await openToolSignIn(start.url)
                else if (start.step === 'paste' && browsing.current) {
                    select(result.connection)
                    setRedirect(start)
                }
            }
            list.refresh()
            readyCatalog.refresh()
        } catch (error) {
            report(failure(error))
        } finally {
            setBrowseBusy('')
        }
    }

    async function run(label: string, action: () => Promise<void>) {
        if (pending.current) return
        pending.current = true
        work(label)
        clear()
        try {
            await action()
        } catch (e) {
            if (label === acceptanceLabel) {
                inspect(undefined)
                setTools(undefined)
                catalog.refresh()
                report('Couldn’t confirm the change. Check the saved definition before accepting again.')
            } else report(failure(e))
        } finally {
            pending.current = false
            work('')
        }
    }

    const connection = server?.id
    async function reloadSignIn(expectSignedIn: boolean) {
        if (!mounted.current) return
        const rows = await request<ToolServer[]>('toolConnections', { view: 'editor' })
        const latest = rows.find((row) => row.id === connection)
        if (!latest) {
            backToList()
            report('This connection is no longer available.')
            return
        }
        select(latest)
        setTools(undefined)
        catalog.refresh()
        search('')
        if (expectSignedIn && latest.signIn !== 'signed_in') report('Sign-in didn’t finish. Start again.')
        if (!expectSignedIn && latest.signIn !== 'needs_sign_in') report('Couldn’t verify sign-out. Reload the connection.')
    }
    function backToList() {
        access.reset()
        select(undefined)
        catalog.refresh()
        setTools(undefined)
        search('')
        list.invalidate()
    }
    function finish(ticket?: string) {
        void run('Checking sign-in…', async () => {
            if (ticket) await request('finishToolSignIn', { connection, ticket })
            await reloadSignIn(true)
        })
    }
    async function finishPasted() {
        const address = pastedReturn(returned)
        if (!address) {
            report(pasteProblem)
            return
        }
        if (pending.current) return
        pending.current = true
        work('Checking sign-in…')
        report('')
        try {
            try {
                await request('finishToolSignIn', { connection, address })
            } catch (e) {
                // Any other failure may not have reached the server, so the address can be sent again.
                if (!(e instanceof SignInRefused)) {
                    report('Couldn’t confirm sign-in. Check your connection and choose Finish sign-in again.')
                    return
                }
            }
            clear()
            await reloadSignIn(true)
        } catch (e) {
            report(failure(e))
        } finally {
            pending.current = false
            work('')
        }
    }
    useEffect(() => {
        if (!opened || !connection) return
        return listenForToolReturn(connection, finish)
    }, [opened, connection, request])

    const canKeepHeader = server?.authKind === 'header' && (manage || server.signInScope === 'per_user')
    if ((editing === 'api' || editing === 'operations') && manage) {
        return (
            <OpenApiAdd
                request={request}
                prompt={discardPrompt}
                setEdited={setEdited}
                setSaving={setSavingEditor}
                connection={editing === 'operations' ? server?.id : undefined}
                cancel={() => leave(() => {
                    edit(undefined)
                    if (!server) list.refresh()
                })}
                saved={(result) => {
                    edit(undefined)
                    list.refresh()
                    if (result && typeof result === 'object' && result && 'connection' in result) {
                        showDiscovery(result as Discovery)
                    } else if (server) {
                        setTools(undefined)
                        catalog.refresh()
                    }
                }}
            />
        )
    }
    if (editing && (manage || (editing === 'header' && canKeepHeader))) {
        return (
            <ToolConnectionEditor
                request={request}
                server={server}
                replace={editing === 'header'}
                access={showAccess ? access : undefined}
                catalog={ready ? all : undefined}
                saving={savingEditor}
                setEdited={setEdited}
                setSaving={setSavingEditor}
                prompt={discardPrompt}
                cancel={() => leave(() => {
                    edit(undefined)
                    if (!server) list.refresh()
                })}
                saved={(saved, result, settingsChanged) => {
                    edit(undefined)
                    if (result) showDiscovery(result)
                    else {
                        select(saved)
                        notify(editing === 'header'
                            ? 'Header replaced. Refresh tools to check the new credential.'
                            : settingsChanged ? 'Connection settings saved.' : '')
                    }
                }}
            />
        )
    }

    const tools = all ?? []
    const term = query.trim().toLowerCase()
    const matches = term ? tools.filter((item) =>
        [item.name, item.title, item.description].some((part) => part?.toLowerCase().includes(term))) : tools
    const shared = server?.signInScope === 'space'
    const canSign = server?.authKind === 'oauth' && (manage || !shared)
    const canHeader = server?.authKind === 'header' && (manage || !shared)
    const disabled = server?.status === 'disabled'
    const state = server && status(server)
    const header = (
        <View style={[s.bar, { borderColor: c.line }]}>
            {server && (!confirm || confirm === 'review') && !redirect && <Button title={tool ? 'Back to tools' : 'All connections'} icon="‹" disabled={!!busy || access.saving} press={back} />}
            <View style={s.fill}>
                <T kind={server ? 'name' : 'title'} one>{server?.name ?? 'Connections'}</T>
                <T kind="sub" one>{space}</T>
            </View>
            {server && manage && !tool && (!busy || discovering) && !confirm && !redirect && (
                <Button title="Edit connection" disabled={discovering || access.saving} press={() => { clear(); edit('edit') }}>
                    <T color={c.live}>Edit</T>
                </Button>
            )}
            {!server && <Button title="Reload saved connections" icon="↻" disabled={list.loading}
                press={() => { clear(); list.refresh() }} />}
        </View>
    )
    const feedback = (
        <View accessibilityLiveRegion="polite">
            {!!problem && <FocusTarget label={problem}><Problem text={problem} /></FocusTarget>}
            {!!message && <T color={c.live}>{message}</T>}
        </View>
    )
    if (!server) {
        return (
            <View style={s.fill}>
                {header}
                <SectionPane tabs={tabs}>
                    {list.loading && !list.previous ? <View style={s.inset}><Pending>Loading tool connections…</Pending></View> : (!list.previous && list.notice) || (
                        <FlatList data={showBrowse ? [] : list.data ?? list.previous} keyExtractor={(row) => row.id} contentContainerStyle={s.inset}
                            ListHeaderComponent={
                                <View style={s.group}>
                                    {(!!problem || !!message) && feedback}
                                    {list.loading && <Pending>Refreshing tool connections…</Pending>}
                                    {!list.loading && !list.data?.length && (
                                        <>
                                            <T kind="name">No tool servers connected</T>
                                            <T>{manage ? 'Connect an MCP server and choose which bots can use its tools.'
                                                : 'Ask a space owner or admin to add a tool server.'}</T>
                                        </>
                                    )}
                                    {manage && !list.loading && !showBrowse && (
                                        <View style={[s.row, { flexWrap: 'wrap' }]}>
                                            <Button title="Add tool server" mark="Plus" primary style={s.listAction}
                                                press={() => { clear(); edit('add') }} />
                                            <Button title="Add from an API description" style={s.listAction}
                                                press={() => { clear(); edit('api') }} />
                                        </View>
                                    )}
                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                        <Button title="Connected" active={!showBrowse} press={() => setBrowse(false)} />
                                        <Button title="Browse" active={!!showBrowse} press={() => setBrowse(true)} />
                                    </View>
                                    {showBrowse && (
                                        <View style={s.group}>
                                            <T kind="name">Ready tool servers</T>
                                            <Input label="Search tool servers" value={catalogQuery} onChangeText={findCatalog} />
                                            {!manage && <T>An owner or admin of this space can connect this tool server.</T>}
                                            {readyCatalog.loading && <Pending>Loading tool servers.</Pending>}
                                            {!!browseBusy && <Pending>{browseBusy}</Pending>}
                                            {readyCatalog.notice}
                                            {(readyCatalog.data ?? []).map((entry) => (
                                                <View key={entry.id} style={s.group} accessibilityLabel={`${entry.name}, ${entry.purpose}`}>
                                                    <T kind="name">{entry.name}</T>
                                                    <T>{entry.purpose}</T>
                                                    <T kind="sub">{entry.publisher}</T>
                                                    {entry.source === 'operator' && <T kind="sub">Added by this server</T>}
                                                    {entry.connected ? <T color={c.success}>Connected</T>
                                                        : manage && connecting === entry.id
                                                            ? <ConnectCard offer={entry} request={request} manage
                                                                connected={() => { setConnecting(undefined); list.refresh(); readyCatalog.refresh() }} />
                                                            : manage ? <Button title="Connect" disabled={!!browseBusy}
                                                                press={() => void connectReady(entry)} />
                                                            : null}
                                                </View>
                                            ))}
                                            {!readyCatalog.loading && catalogQuery && !(readyCatalog.data ?? []).length && (
                                                <Button title={`No tool server matches "${catalogQuery}". Clear search`}
                                                    press={() => findCatalog('')} />
                                            )}
                                        </View>
                                    )}
                                </View>
                            }
                            renderItem={({ item }) => (
                                <Button title={item.name} disabled={list.loading} style={[s.item, { backgroundColor: c.panel }]}
                                    press={() => { clear(); select(item) }}>
                                    <Icon name="Connections" color={c.sub} />
                                    <View style={s.fill}>
                                        <T kind="name" one>{item.name}</T>
                                        <T kind="mono" one color={c.sub}>{item.url}</T>
                                        <T kind="sub" color={item.status === 'failed' ? c.error : c.live}>{status(item)}</T>
                                    </View>
                                    <Icon name="Next" color={c.sub} />
                                </Button>
                            )} />
                    )}
                </SectionPane>
            </View>
        )
    }

    function confirmed(action: Confirm) {
        if (action === 'signOut' && canSign) {
            void run('Removing sign-in…', async () => {
                await request('removeToolSignIn', { connection })
                await reloadSignIn(false)
            })
        } else if (action === 'remove' && manage) {
            void run('Removing connection…', async () => {
                await request('removeToolConnection', { connection })
                backToList()
                notify('Connection removed.')
            })
        } else if (action === 'review' && manage && tool?.change) {
            const definitionHash = tool.change.definitionHash
            void run(acceptanceLabel, async () => {
                await request('reviewConnectionTool', { connection, tool: tool.id, definitionHash })
                setTools(undefined)
                catalog.refresh()
                inspect(undefined)
                notify('Definition accepted for all bots.')
            })
        }
    }

    if ((busy && !discovering && !accepting) || (confirm && confirm !== 'review') || redirect) {
        return (
            <View style={s.fill}>
                {header}
                {discardPrompt}
                <ScrollView contentContainerStyle={[s.page, c.settings?.page]}>
                    {busy ? <Pending>{busy}</Pending> : confirm && confirm !== 'review' ? (
                        <>
                            <FocusTarget label={prompts[confirm]}><T kind="mono" select>{tool?.name || server.url}</T></FocusTarget>
                            <T>{confirm === 'signOut' && shared
                                ? 'Remove the shared sign-in? All bots in this space will lose access to this account.'
                                : prompts[confirm]}</T>
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                <Button title="Cancel" press={clear} />
                                <Button title="Confirm removal" primary destructive mark="Trash" press={() => confirmed(confirm)} />
                            </View>
                        </>
                    ) : redirect && (
                        <>
                            <T kind="name">{shared ? 'Sign in for everyone' : 'Sign in with your account'}</T>
                            <T>Continue only if you recognize this sign-in service.</T>
                            <T kind="mono" select>{redirect.host}</T>
                            {redirect.step === 'paste'
                                ? <T>After you approve, the browser ends on a page that can’t open. Copy that page’s full address and paste it here. Don’t share it with anyone.</T>
                                : opened && <T>Finish in your browser, then return here to check the connection.</T>}
                            {!!problem && feedback}
                            <Button title={opened ? 'Reopen sign-in' : 'Continue in browser'} primary={!opened}
                                press={() => {
                                    if (redirect.step === 'paste') {
                                        setOpened(true)
                                        report('')
                                        openExternal(redirect.url).catch(() => report('Couldn’t open the browser.'))
                                        return
                                    }
                                    const current = ++attempt.current
                                    setOpened(true)
                                    report('')
                                    openToolSignIn(redirect.url).then((ticket) => {
                                        if (ticket && mounted.current && current === attempt.current) finish(ticket)
                                    }).catch(() => {
                                        if (current !== attempt.current) return
                                        setOpened(false)
                                        report('Sign-in didn’t finish. Check your browser and try again.')
                                    })
                                }} />
                            {opened && redirect.step === 'paste' && (
                                <>
                                    <T>Final page address</T>
                                    <Input label="Final page address" value={returned} onChangeText={enterReturned} secureTextEntry
                                        autoCorrect={false} autoCapitalize="none" autoComplete="off" importantForAutofill="no" />
                                    <Button title="Finish sign-in" primary disabled={!returned.trim()} press={() => void finishPasted()} />
                                </>
                            )}
                            {opened && redirect.step === 'redirect' && <Button title="Check sign-in" primary press={() => finish()} />}
                            <Button title="Cancel" press={clear} />
                        </>
                    )}
                </ScrollView>
            </View>
        )
    }

    if (tool && choosing && manage && beforeLeave) {
        if (bot) return <Tools key={bot.id} bot={bot} request={request} guard={beforeLeave}
            target={{ toolId: tool.id, connection: server.id }} backTitle="Back to bot selection"
            back={() => assign(undefined)} />
        const query = botQuery.trim().toLowerCase()
        const bots = crew.data?.filter(b => [b.name, b.handle].some(v => v.toLowerCase().includes(query)))
        return (
            <View style={s.fill}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title="Back to tool" icon="‹" press={back} />
                    <View style={s.fill}>
                        <FocusTarget label="Choose a bot"><T kind="name">Choose a bot</T></FocusTarget>
                        <T kind="sub" one>{tool.title || tool.name}</T>
                    </View>
                </View>
                <FlatList data={bots} contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled"
                    keyExtractor={b => b.id}
                    ListHeaderComponent={<View style={s.group}>
                        <T>Review one bot’s access. Nothing changes until you save.</T>
                        <Input label="Find a bot" value={botQuery} onChangeText={findBot} autoCapitalize="none" />
                    </View>}
                    ListEmptyComponent={crew.loading ? <Pending>Loading bots…</Pending> : crew.notice ??
                        <T>{query ? 'No matching bots.' : 'No bots in this space yet.'}</T>}
                    renderItem={({ item }) => <Row title={item.name} detail={item.handle} press={() => assign(item)} />} />
            </View>
        )
    }
    if (tool) {
        return (
            <View style={s.fill}>
                {header}
                <ScrollView contentContainerStyle={[s.page, c.settings?.page]}>
                    <T kind="mono" select>{tool.name}</T>
                    <T color={tool.needsReview ? c.error : c.live}>{toolStatus(tool)}</T>
                    <T kind="sub">Sensitivity: {tool.sensitivity}</T>
                    {manage && beforeLeave && !confirm && !busy && tool.state !== 'missing' && (
                        <Button title="Review bot access" mark="Crew" primary={!tool.needsReview} press={() => choose(true)} />
                    )}
                    {!!problem && feedback}
                    {tool.change ? (
                        <>
                            {(confirm === 'review' || accepting) && <ConfirmDefinition name={tool.name}
                                busy={accepting} confirm={() => confirmed('review')} cancel={clear} />}
                            <DefinitionComparison previous={tool.change.reviewed}
                                current={{ ...tool, ...tool.change }} />
                            {manage && tool.state === 'available'
                                ? <Button title="Accept change" primary press={() => ask('review')} />
                                : <T>Only a space admin can accept changes to a listed tool.</T>}
                        </>
                    ) : (
                        <>
                            {!!tool.title && <T kind="name">{tool.title}</T>}
                            <T kind="name">Description from the connection</T>
                            <T select>{tool.description || 'No description provided.'}</T>
                            {tool.needsReview && <Button title="Reload definition" press={() => {
                                inspect(undefined)
                                setTools(undefined)
                                catalog.refresh()
                            }} />}
                        </>
                    )}
                </ScrollView>
            </View>
        )
    }

    const columns = showAccess && c.settings
    const saveAccess = showAccess && locked && <View style={s.group}>
        <AccessSummary access={access} />
        <View style={[s.row, { flexWrap: 'wrap' }]}>
            <Button title="Reset" disabled={access.saving} press={access.reset} />
            <Button title={access.saving ? 'Saving…' : 'Save bot access'} primary style={{ flexGrow: 1 }}
                disabled={access.saving || access.loadingPicks || discovering} press={() => { notify(''); void access.save() }} />
        </View>
    </View>
    return (
        <View style={s.fill}>
            {header}
            {discardPrompt}
            <FlatList data={matches} keyExtractor={(item) => item.id} keyboardShouldPersistTaps="handled"
                contentContainerStyle={[s.page, c.settings?.page, columns && { maxWidth: columns.workspace }]}
                ListHeaderComponent={
                    <View style={c.settings ? { gap: c.settings.inset.gap } : s.group}>
                        {(!!problem || !!message) && feedback}
                        {manage && tools.some(item => item.needsReview && item.state === 'available') &&
                            <ConnectionReview connection={server.id} name={server.name} request={request}
                                disabled={discovering || locked || dirty} reload={() => {
                                    clear()
                                    setTools(undefined)
                                    catalog.refresh()
                                }} />}
                        <View style={columns ? columns.access : s.group}>
                            {showAccess && <View style={[s.group, columns && columns.bots]}>
                                <ConnectionAccess access={access} catalog={all} disabled={discovering || access.saving} />
                                {!pinned && saveAccess}
                            </View>}
                            {!ready && !!access.picked.length && <T>Connection saved. Bot access is pending until tools are discovered and you save access.</T>}
                            <View style={[s.panel, { backgroundColor: c.panel }, columns && columns.server]}>
                                <T kind="name" color={server.status === 'failed' ? c.error : c.live}>{state}</T>
                                <T kind="mono" lines={columns ? 2 : 1} select>{server.url}</T>
                                <T kind="sub">{server.authKind === 'header'
                                    ? server.signIn === 'signed_in'
                                        ? shared ? 'Shared header' : 'Your key is saved'
                                        : shared ? 'Shared header needed' : 'Your key is needed'
                                    : !server.signIn
                                    ? 'No authentication' : server.signIn === 'signed_in'
                                    ? shared ? 'Signed in for everyone' : 'Signed in with your account'
                                    : shared ? 'Shared sign-in' : 'Personal sign-in'}</T>
                                <T kind="sub">{protocols.find((p) => p.value === server.protocolMode)?.label} protocol, {server.trust}</T>
                                {!!server.lastListedAt && <T kind="sub">Last discovery {new Date(server.lastListedAt).toLocaleString()}</T>}
                                {needsSignIn && !disabled && <T>{server.authKind === 'header'
                                    ? !canHeader ? 'Ask a space admin to add the shared key.'
                                        : shared ? 'Bots will use this key for everyone in the space.'
                                        : 'Add your own key to use these tools. Other people keep theirs.'
                                    : !canSign ? 'Ask a space admin to sign in for everyone.'
                                    : shared ? 'Bots will use this account for everyone in the space.'
                                    : 'Sign in to use these tools with your own account.'}</T>}
                                {!needsSignIn && server.status === 'failed' && !problem && (
                                    <T>{!manage ? 'Ask a space admin to refresh tools.'
                                        : server.authKind === 'header' ? 'Check the server address and replace the header if it expired.'
                                        : 'Check the server address and access, then try again.'}</T>
                                )}
                                {disabled && <T>Ask the server operator to enable this connection.</T>}
                                {canHeader && needsSignIn && !disabled && (
                                    <Button title={shared ? 'Add the shared key' : 'Add your key'} primary
                                        press={() => leave(() => { clear(); edit('header') })} />
                                )}
                                {canSign && needsSignIn && !disabled && (
                                    <Button title={shared ? 'Sign in for everyone' : 'Sign in'} primary press={() =>
                                        run('Starting sign-in…', async () => {
                                            const result = await request<SignInStart>('beginToolSignIn', {
                                                connection, native: Platform.OS !== 'web',
                                            })
                                            if (result.step === 'connected') await reloadSignIn(true)
                                            else setRedirect(result)
                                        })} />
                                )}
                                {manage && !needsSignIn && !disabled && (
                                    <Button title={server.lastListedAt ? 'Refresh tools' : 'Discover tools'} primary={!ready}
                                        disabled={discovering || locked} press={() => run(discoveryLabel, async () =>
                                            showDiscovery(await request<Discovery>('refreshToolConnection', { connection }), true))} />
                                )}
                                {manage && server.kind === 'openapi' && !disabled && (
                                    <Button title="Change operations" disabled={discovering || locked}
                                        press={() => { clear(); edit('operations') }} />
                                )}
                                {(manage || (canSign && server.signIn !== 'needs_sign_in') || (canHeader && server.signIn === 'signed_in')) && (
                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                        {canHeader && server.signIn === 'signed_in' && (
                                            <Button title={shared ? 'Replace header' : 'Replace your key'} disabled={discovering || locked} press={() => leave(() => { clear(); edit('header') })} />
                                        )}
                                        {canSign && server.signIn !== 'needs_sign_in' && (
                                            <Button title="Remove sign-in" disabled={discovering || locked} press={() => leave(() => ask('signOut'))}>
                                                <T color={c.error}>Sign out</T>
                                            </Button>
                                        )}
                                        {manage && <Button title="Remove connection" label="Remove server" destructive mark="Trash" disabled={discovering || locked} press={() => leave(() => ask('remove'))} />}
                                    </View>
                                )}
                            </View>
                        </View>
                        {discovering && <Pending focus slow={tools.length > 1 ? 'You can still search the saved tools below.' :
                            'Still waiting for the tool server.'}>{busy}</Pending>}
                        {!!tools.length && <T kind={c.settings ? 'chatName' : 'name'}>Saved tools</T>}
                        {(tools.length > 1 || !!query) && <Input label="Search tools" value={query} onChangeText={search} clearButtonMode="while-editing" />}
                    </View>
                }
                renderItem={({ item }) => (
                    <Row wrap disabled={discovering || access.saving} title={item.title || item.name} detail={item.description} tag={toolStatus(item)}
                        press={() => leave(() => { clear(); inspect(item) })} />
                )}
                ListEmptyComponent={catalog.loading ? <Pending>Loading saved tools…</Pending> : catalog.notice ?? (
                    term ? <Button title="No matches. Clear search" press={() => search('')} />
                        : discovering || needsSignIn || disabled || problem || server.status === 'failed' ? undefined
                        : <T>{server.lastListedAt ? 'The server returned no tools. Check which tools this account can access.'
                            : manage ? 'Discover tools to see what this server offers.' : 'Ask a space admin to discover tools.'}</T>
                )}
            />
            {pinned && saveAccess && <View style={[s.page, columns && { maxWidth: columns.workspace }, { borderTopWidth: s.bar.borderBottomWidth, borderColor: c.line }]}>
                {saveAccess}
            </View>}
        </View>
    )
}
