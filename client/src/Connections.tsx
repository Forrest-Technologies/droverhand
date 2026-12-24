import SectionPane from './SectionPane'
import { Pending } from './Feedback'
import { connections, type ConnectionTab } from './screenRoutes'
import React, { useMemo, useRef, useState } from 'react'
import { FlatList, View } from 'react-native'
import { failure, type Request, type Connection } from './client'
import GitAccounts from './GitAccounts'
import PhoneProviders from './PhoneProviders'
import Extensions from './ExtensionLibrary'
import Skills from './SkillScreens'
import ToolServers from './ToolServers'
import type { ModelInfo } from './catalog'
import { loadingModels, modelChoices } from './modelChoice'
import ModelList, { useFavorites } from './ModelList'
import ModelDetail from './ModelDetail'
import { Button, Icon, Problem, Row, T, s } from './ui'
import { useTheme } from './theme'
import { useOptions } from './EditorChoices'
import DecisionModelSettings from './DecisionModelSettings'
import ModelSignIn from './ModelSignIn'
import ModelConnectionEditor from './ModelConnectionEditor'
import { removalProblem, testConnection, type TestResult } from './modelConnectionForm'

function friendly(value: string) {
    return value.charAt(0).toUpperCase() + value.slice(1).replaceAll('_', ' ')
}
type Props = {
    beforeLeave?: import('./useEditorExit').Guard
    request: Request
    space: string
    manage: boolean
    section?: ConnectionTab
    choose?: (tab: ConnectionTab, item?: string) => void
    /** The skill a person followed from a message. */
    skill?: string
    /** Setup shows only models and lets the person continue with a ready connection. */
    onReady?: (connection: Connection) => void
}

export default function Connections({ beforeLeave, request, space, manage, section = 'Models', choose, skill, onReady }: Props) {
    const c = useTheme()
    const modelsOpen = section === 'Models'
    const [source, select] = useState<Connection>()
    const [entry, show] = useState<ModelInfo>()
    const [editing, edit] = useState(false)
    const [query, search] = useState('')
    const [confirm, ask] = useState<'fetch' | 'remove' | 'signOut'>()
    const [working, work] = useState('')
    const pending = useRef(false)
    const [problem, report] = useState('')
    const [test, setTest] = useState<TestResult>()
    const [fetched, setFetched] = useState<ModelInfo[]>()
    const models = useOptions<Connection[]>(request, 'connections', modelsOpen ? {} : null)
    const rows = models.data ?? models.previous
    const current = models.data?.find((item) => item.id === source?.id)
    const model = current ?? source
    const missing = model && models.data && !current
    const catalog = useOptions<ModelInfo[]>(
        request,
        'catalog',
        source ? { connection: source.id } : null,
    )
    const entries = fetched ?? catalog.data ?? catalog.previous ?? []
    const offered = useMemo(() => modelChoices(entries), [entries])
    const favorites = useFavorites(request, source?.id)
    const canEdit = manage && modelsOpen
    const busy = !!working

    function reset() {
        search('')
        report('')
        ask(undefined)
        setTest(undefined)
        setFetched(undefined)
    }
    function reload() {
        report('')
        ask(undefined)
        setTest(undefined)
        setFetched(undefined)
        models.refresh()
        if (source) {
            catalog.refresh()
            favorites.refresh()
        }
    }
    async function run(connection: Connection, action: 'test' | 'remove' | 'fetch' | 'signOut') {
        if ((!canEdit && action !== 'signOut') || pending.current) return
        pending.current = true
        ask(undefined)
        report('')
        const progress = {
            signOut: 'Signing out…',
            test: 'Testing connection…',
            remove: 'Removing connection…',
            fetch: 'Fetching models…',
        }
        work(progress[action])
        const args = { connection: connection.id }
        try {
            if (action === 'test') {
                const result = await testConnection(request, connection)
                select(result.connection)
                setTest(result)
                catalog.refresh()
                favorites.refresh()
                setFetched(undefined)
                search('')
                models.refresh()
            } else if (action === 'signOut') {
                await request('signOutModel', args)
                reset()
                models.refresh()
                catalog.refresh()
                favorites.refresh()
            } else if (action === 'remove') {
                await request('removeModelConnection', args)
                reset()
                select(undefined)
                models.invalidate()
            } else {
                const response = await request<{ succeeded: boolean; models: ModelInfo[] }>('fetchCatalog', args)
                if (response.succeeded) {
                    setFetched(response.models)
                    favorites.refresh()
                    search('')
                } else report('The provider couldn’t return a catalog. The saved list is still available.')
            }
        } catch (error) {
            report(action === 'remove' ? removalProblem(error) : failure(error))
        } finally {
            pending.current = false
            work('')
        }
    }

    function signedIn(connection: Connection) {
        edit(false)
        reset()
        select(connection)
        favorites.refresh()
        models.refresh()
        catalog.refresh()
    }

    if (editing && model?.kind.endsWith('_signin')) {
        return <ModelSignIn request={request} kind={model.kind} name={model.name} saved={signedIn} cancel={() => edit(false)} />
    }
    if (editing && modelsOpen && (!model || canEdit)) {
        return (
            <ModelConnectionEditor
                request={request}
                connection={model}
                personalOnly={!manage}
                cancel={() => {
                    edit(false)
                    models.refresh()
                }}
                saved={(connection) => {
                    if (connection.kind.endsWith('_signin')) return signedIn(connection)
                    edit(false)
                    void run(connection, 'test')
                }}
            />
        )
    }

    const tabs = (Object.keys(connections) as ConnectionTab[]).map((name) => (
        <Button key={name} title={name} active={section === name}
            style={{ flexGrow: 1, maxWidth: '100%' }}
            press={() => choose?.(name)} />
    ))
    if (!onReady) {
        const props = { request, space, manage, tabs }
        if (section === 'Tools') return <ToolServers beforeLeave={beforeLeave} {...props} />
        if (section === 'Decision model') return <DecisionModelSettings {...props} />
        if (section === 'Git') return <GitAccounts {...props} />
        if (section === 'Phone') return <PhoneProviders {...props} />
        if (section === 'Skills') return <Skills {...{ beforeLeave, skill }} {...props} />
        if (section === 'Extensions') return <Extensions {...props} openSkill={choose && (id => choose('Skills', id))} />
    }

    if (entry && model && !missing) {
        return <ModelDetail request={request} connection={model} item={entry}
            favorites={favorites} manage={canEdit} back={() => show(undefined)}
            changed={() => {
                setFetched(undefined)
                catalog.refresh()
            }} />
    }

    const personal = model?.kind.endsWith('_signin')
    const active = model?.signInStatus === 'active'
    const ready = current?.status === 'ready' && (!personal || active) && test?.succeeded !== false
    const controls = model && current && !catalog.loading && !missing && canEdit && confirm !== 'signOut' && (
        confirm ? (
            <View style={[s.panel, { backgroundColor: c.panel }]}>
                <T>
                    {confirm === 'remove'
                        ? `Remove ${model.name} from this space? This deletes its saved models, favorites and API key.`
                        : `Contact ${model.name} to update the saved list of models for this space?`}
                </T>
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="Cancel" press={() => ask(undefined)} />
                    {confirm === 'remove' ? (
                        <Button title="Confirm removal" primary destructive mark="Trash" press={() => run(model, 'remove')} />
                    ) : (
                        <Button title="Fetch models" primary press={() => run(model, 'fetch')} />
                    )}
                </View>
            </View>
        ) : (
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                {!personal && <Button title="Test connection" press={() => run(model, 'test')} />}
                {!model.kind.endsWith('_signin') && (
                    <Button title={model.hasKey ? 'Replace API key' : 'Add API key'} press={() => edit(true)} />
                )}
                <Button title="Update from provider" press={() => ask('fetch')} />
                <Button title="Remove connection" destructive mark="Trash" press={() => ask('remove')} />
            </View>
        )
    )

    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                {!!source && (
                    <Button
                        title="All connections"
                        icon="‹"
                        disabled={busy}
                        press={() => {
                            show(undefined)
                            reset()
                            select(undefined)
                            catalog.refresh()
                            favorites.refresh()
                            models.refresh()
                        }}
                    />
                )}
                <View style={s.fill}>
                    <T kind={source ? 'name' : 'title'} one>
                        {model?.name || source?.name || (onReady ? 'Model connections' : 'Connections')}
                    </T>
                    <T kind="sub" one>{space}</T>
                </View>
                <Button
                    title="Reload saved connections"
                    icon="↻"
                    disabled={busy || models.loading || catalog.loading}
                    press={reload}
                />
            </View>
            <SectionPane tabs={!source && !onReady && !busy && tabs}>
                {busy ? (
                    <View style={s.inset}>
                        <Pending focus>{working}</Pending>
                        {!!model && <T kind="sub">{friendly(model.status)} — last saved status</T>}
                    </View>
                ) : missing ? (
                    <View style={s.inset}>
                        <T>This connection is no longer available. Go back to choose another.</T>
                    </View>
                ) : !source && models.loading && !rows ? (
                    <View style={s.inset}>
                        <Pending>Loading connections…</Pending>
                    </View>
                ) : !source ? (
                    (!rows && models.notice) || (
                        <FlatList<Connection>
                            data={rows}
                            contentContainerStyle={s.inset}
                            keyExtractor={(v) => v.id}
                            ListHeaderComponent={
                                <View style={s.group}>
                                    {models.loading && <Pending>Refreshing connections…</Pending>}
                                    {!rows?.length && (
                                        <T>
                                            {manage
                                                ? 'Connect a model provider so bots in this space can reply.'
                                                : 'Ask a space owner or admin to connect a model provider.'}
                                        </T>
                                    )}
                                    {models.loading ? null : manage ? (
                                        <Button title="Connect a model" mark="Plus" primary style={s.listAction}
                                            press={() => edit(true)} />
                                    ) : (
                                        <Button title="Sign in to a provider" press={() => edit(true)} />
                                    )}
                                </View>
                            }
                            renderItem={({ item }) => (
                                <Row
                                    title={item.name}
                                    face={<Icon name="Connections" color={c.live} />}
                                    detail={friendly(item.kind)}
                                    tag={item.signInStatus ? (item.signInStatus === 'active' ? 'Signed in' : 'Sign-in required') : friendly(item.status)}
                                    disabled={models.loading} press={() => select(item)}
                                />
                            )}
                        />
                    )
                ) : (
                    <ModelList
                        key={source.id}
                        rows={offered}
                        refreshing={models.loading || catalog.loading}
                        favorites={favorites}
                        query={query}
                        search={search}
                        choose={row => show(entries.find(item => item.model === row.key))}
                        header={
                            <View style={s.group}>
                                {model ? (
                                    <>
                                        {test ? (
                                            <View accessibilityLiveRegion="polite">
                                                <T color={test.succeeded ? c.live : c.error}>{test.message}</T>
                                            </View>
                                        ) : (
                                            <T color={model.status === 'failed' ? c.error : c.live}>
                                                {personal ? (active ? 'Signed in' : 'Sign-in required') : friendly(model.status)}
                                            </T>
                                        )}
                                        {!!model.lastCheckedAt && (
                                            <T kind="sub">Last checked {new Date(model.lastCheckedAt).toLocaleString()}</T>
                                        )}
                                        {!!model.defaultModel && (
                                            <View>
                                                <T kind="sub">Default model</T>
                                                <T one kind="mono">{model.defaultModel}</T>
                                            </View>
                                        )}
                                        {models.loading ? (
                                            <Pending>Checking saved connections…</Pending>
                                        ) : models.notice}
                                        {!models.loading && !!catalog.previous && <Pending>Refreshing saved models…</Pending>}
                                        {!!problem && <Problem text={problem} />}
                                        {personal && current && !confirm && (
                                            <Button title={active ? 'Sign out of provider' : 'Sign in to provider'}
                                                press={() => active ? ask('signOut') : edit(true)} />
                                        )}
                                        {confirm === 'signOut' && (
                                            <>
                                                <T>Sign out of {model.name}? Other people keep their own sign-ins.</T>
                                                <Button title="Confirm sign-out" press={() => run(model, 'signOut')} />
                                                <Button title="Cancel" press={() => ask(undefined)} />
                                            </>
                                        )}
                                        {controls}
                                        {onReady && !confirm && ready && (
                                            <Button
                                                title="Use this connection"
                                                primary
                                                press={() => onReady(current)}
                                            />
                                        )}
                                        <T kind="name">Saved models</T>
                                    </>
                                ) : null}
                            </View>
                        }
                        empty={catalog.loading && !fetched ? (
                            <Pending>{loadingModels}</Pending>
                        ) : catalog.notice ?? (
                            <T>No models are saved in this catalog.</T>
                        )}
                    />
                )}
            </SectionPane>
        </View>
    )
}
