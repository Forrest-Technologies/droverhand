import React, { useRef, useState } from 'react'
import { ActivityIndicator, FlatList, ScrollView, View } from 'react-native'
import { failure, type Request, type Connection } from './client'
import { filterCatalog, supported, type ConnectedTool, type ModelInfo, type ToolSource } from './catalog'
import { Button, Icon, Input, Problem, Row, T, s } from './ui'
import { useTheme } from './theme'
import { useOptions } from './EditorChoices'
import DecisionModelSettings from './DecisionModelSettings'
import ModelSignIn from './ModelSignIn'
import ModelConnectionEditor from './ModelConnectionEditor'
import { removalProblem, testConnection, type TestResult } from './modelConnectionForm'

type Source = Connection | ToolSource
type Entry = ModelInfo | ConnectedTool
function modelLabel(m: ModelInfo) {
    return m.displayName || m.model
}
function friendly(value: string) {
    return value.charAt(0).toUpperCase() + value.slice(1).replaceAll('_', ' ')
}
function Facts({ entry }: { entry: Entry }) {
    const c = useTheme()
    if ('model' in entry) {
        const cap = entry.capabilities,
            features = supported(entry)
        return (
            <ScrollView contentContainerStyle={s.inset}>
                <T kind="title" one>
                    {modelLabel(entry)}
                </T>
                {entry.displayName !== entry.model && (
                    <T kind="mono" one select>
                        {entry.model}
                    </T>
                )}
                <T color={c.live}>{friendly(entry.state)}</T>
                {!!entry.privacyMode && <T>Privacy: {friendly(entry.privacyMode)}</T>}
                {cap.contextSize != null && (
                    <T>Context length: {cap.contextSize.toLocaleString()} tokens</T>
                )}
                {cap.maxOutputSize != null && (
                    <T>Maximum output: {cap.maxOutputSize.toLocaleString()} tokens</T>
                )}
                {!!features.length && (
                    <>
                        <T kind="name">Supported features</T>
                        <T>{features.join(', ')}</T>
                    </>
                )}
                {!!cap.reasoningEfforts?.length && (
                    <>
                        <T kind="name">Reasoning effort</T>
                        <T>{cap.reasoningEfforts.join(', ')}</T>
                    </>
                )}
                {!!entry.operatorSet?.length && (
                    <>
                        <T kind="name">Set by an administrator</T>
                        <T>{entry.operatorSet.map(friendly).join(', ')}</T>
                    </>
                )}
                <T kind="sub">Last seen {new Date(entry.lastSeenAt).toLocaleString()}</T>
            </ScrollView>
        )
    }
    return (
        <ScrollView contentContainerStyle={s.inset}>
            <T kind="title" one>
                {entry.title || entry.name}
            </T>
            {!!entry.title && (
                <T kind="mono" one select>
                    {entry.name}
                </T>
            )}
            <T color={entry.needsReview ? c.error : c.live}>
                {entry.needsReview ? 'Needs review' : friendly(entry.state)}
            </T>
            <T>Sensitivity: {friendly(entry.sensitivity)}</T>
            <T kind="name">Description from the connection</T>
            <T select>{entry.description || 'No description provided.'}</T>
        </ScrollView>
    )
}

type Props = {
    request: Request
    space: string
    manage: boolean
    /** Setup shows only models and lets the person continue with a ready connection. */
    onReady?: (connection: Connection) => void
}

export default function Connections({ request, space, manage, onReady }: Props) {
    const c = useTheme()
    const [tools, chooseTools] = useState(false)
    const [decision, showDecision] = useState(false)
    const [source, select] = useState<Source>()
    const [entry, show] = useState<Entry>()
    const [editing, edit] = useState(false)
    const [query, search] = useState('')
    const [confirm, ask] = useState<'fetch' | 'remove' | 'signOut'>()
    const [working, work] = useState('')
    const pending = useRef(false)
    const [problem, report] = useState('')
    const [test, setTest] = useState<TestResult>()
    const [fetched, setFetched] = useState<ModelInfo[]>()
    const models = useOptions<Connection[]>(request, 'connections', tools ? null : {})
    const toolSources = useOptions<ToolSource[]>(request, 'toolConnections', tools ? {} : null)
    const sources = tools ? toolSources : models
    const rows = sources.data
    const current = models.data?.find((item) => item.id === source?.id)
    const model = source && 'kind' in source ? current ?? source : undefined
    const missing = model && models.data && !current
    const catalog = useOptions<Entry[]>(
        request,
        tools ? 'connectionTools' : 'catalog',
        source ? { connection: source.id } : null,
    )
    const entries = fetched ?? catalog.data ?? []
    const term = query.trim().toLowerCase()
    const results = tools
        ? (entries as ConnectedTool[]).filter((v) =>
              [v.name, v.title, v.description].some((txt) => txt?.toLowerCase().includes(term)),
          )
        : filterCatalog(entries as ModelInfo[], term)
    const canEdit = manage && !tools
    const busy = !!working

    function reset() {
        search('')
        report('')
        ask(undefined)
        setTest(undefined)
        setFetched(undefined)
    }
    function reload() {
        reset()
        sources.refresh()
        if (source) catalog.refresh()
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
                setFetched(undefined)
                search('')
                models.refresh()
            } else if (action === 'signOut') {
                await request('signOutModel', args)
                reset()
                models.refresh()
                catalog.refresh()
            } else if (action === 'remove') {
                await request('removeModelConnection', args)
                reset()
                select(undefined)
                models.refresh()
            } else {
                const response = await request<{ succeeded: boolean; models: ModelInfo[] }>('fetchCatalog', args)
                if (response.succeeded) {
                    setFetched(response.models)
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

    if (decision && !onReady) {
        return <DecisionModelSettings request={request} manage={manage} space={space} back={() => showDecision(false)} />
    }

    function signedIn(connection: Connection) {
        edit(false)
        reset()
        select(connection)
        models.refresh()
        catalog.refresh()
    }

    if (editing && model?.kind.endsWith('_signin')) {
        return <ModelSignIn request={request} kind={model.kind} name={model.name} saved={signedIn} cancel={() => edit(false)} />
    }
    if (editing && !tools && (!model || canEdit)) {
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

    const personal = model?.kind.endsWith('_signin')
    const active = model?.signInStatus === 'active'
    const ready = current?.status === 'ready' && (!personal || active) && test?.succeeded !== false
    const controls = model && !missing && canEdit && confirm !== 'signOut' && (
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
                        <Button title="Confirm removal" press={() => run(model, 'remove')}>
                            <T color={c.error}>Confirm removal</T>
                        </Button>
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
                <Button title="Remove connection" press={() => ask('remove')}>
                    <T color={c.error}>Remove connection</T>
                </Button>
            </View>
        )
    )

    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                {!!source && (
                    <Button
                        title={entry ? 'Back to catalog' : 'All connections'}
                        icon="‹"
                        disabled={busy}
                        press={() => {
                            if (entry) show(undefined)
                            else {
                                reset()
                                select(undefined)
                                catalog.refresh()
                                sources.refresh()
                            }
                        }}
                    />
                )}
                <View style={s.fill}>
                    <T kind={source ? 'name' : 'title'} one>
                        {model?.name || source?.name || (onReady ? 'Model connections' : 'Connections')}
                    </T>
                    <T kind="sub" one>{space}</T>
                </View>
                {!entry && (
                    <Button
                        title="Reload saved connections"
                        icon="↻"
                        disabled={busy || sources.loading || catalog.loading}
                        press={reload}
                    />
                )}
            </View>
            <View style={[s.fill, { width: '100%', maxWidth: s.page.maxWidth, alignSelf: 'center' }]}>
                {!source && !onReady && !busy && (
                    <View style={[s.row, { padding: s.bar.paddingHorizontal }]}>
                        {[false, true].map((value) => (
                            <Button
                                key={String(value)}
                                active={tools === value}
                                title={value ? 'Tools' : 'Models'}
                                style={s.fill}
                                press={() => chooseTools(value)}
                            />
                        ))}
                        <Button title="Decision model" press={() => showDecision(true)} />
                    </View>
                )}
                {busy ? (
                    <View style={[s.inset, s.center]} accessibilityLiveRegion="polite">
                        <ActivityIndicator color={c.live} />
                        <T>{working}</T>
                    </View>
                ) : missing ? (
                    <View style={s.inset}>
                        <T>This connection is no longer available. Go back to choose another.</T>
                    </View>
                ) : entry ? (
                    <Facts entry={entry} />
                ) : !source && sources.loading ? (
                    <View style={s.inset}>
                        <T>Loading connections…</T>
                    </View>
                ) : !source ? (
                    sources.notice ?? (
                        <FlatList<Source>
                            data={rows}
                            contentContainerStyle={s.inset}
                            keyExtractor={(v) => v.id}
                            ListHeaderComponent={
                                !tools ? (
                                    <View style={s.group}>
                                        {!rows?.length && (
                                            <T>
                                                {manage
                                                    ? 'Connect a model provider so bots in this space can reply.'
                                                    : 'Ask a space owner or admin to connect a model provider.'}
                                            </T>
                                        )}
                                        {manage ? (
                                            <Button title="Connect a model" primary press={() => edit(true)} />
                                        ) : (
                                            <Button title="Sign in to a provider" press={() => edit(true)} />
                                        )}
                                    </View>
                                ) : undefined
                            }
                            renderItem={({ item }) => (
                                <Row
                                    title={item.name}
                                    face={<Icon name="Connections" color={c.live} />}
                                    detail={friendly('kind' in item ? item.kind : item.trust)}
                                    tag={friendly('kind' in item && item.signInStatus ? item.signInStatus : item.status)}
                                    press={() => select(item)}
                                />
                            )}
                            ListEmptyComponent={tools ? <T>No tool connections in this space.</T> : undefined}
                        />
                    )
                ) : (
                    <FlatList
                        data={results as Entry[]}
                        contentContainerStyle={s.inset}
                        keyboardShouldPersistTaps="handled"
                        keyExtractor={(v) => ('model' in v ? v.model : v.id)}
                        ListHeaderComponent={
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
                                            <T kind="sub">Checking saved connections…</T>
                                        ) : models.notice}
                                        {!!problem && <Problem text={problem} />}
                                        {personal && !confirm && (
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
                                ) : 'trust' in source && (
                                    <>
                                        <T kind="name">Connected tools</T>
                                        <T>Trust: {friendly(source.trust)}</T>
                                        <T>Sign-in scope: {friendly(source.signInScope)}</T>
                                        {!!source.lastListedAt && (
                                            <T kind="sub">Last listed {new Date(source.lastListedAt).toLocaleString()}</T>
                                        )}
                                    </>
                                )}
                                {entries.length > 1 && (
                                    <Input
                                        label={tools ? 'Search tools' : 'Search models or features'}
                                        value={query}
                                        onChangeText={search}
                                        clearButtonMode="while-editing"
                                    />
                                )}
                            </View>
                        }
                        renderItem={({ item }) =>
                            'model' in item ? (
                                <Row
                                    title={modelLabel(item)}
                                    detail={supported(item).join(', ') || friendly(item.state)}
                                    press={() => show(item)}
                                />
                            ) : (
                                <Row
                                    title={item.title || item.name}
                                    detail={item.description}
                                    tag={item.needsReview ? 'Needs review' : friendly(item.state)}
                                    press={() => show(item)}
                                />
                            )
                        }
                        ListEmptyComponent={catalog.loading && !fetched ? (
                            <T>{tools ? 'Loading tools…' : 'Loading saved models…'}</T>
                        ) : catalog.notice ?? (
                            <T>
                                {term ? 'No matches.' : tools ? 'No tools are listed.' : 'No models are saved in this catalog.'}
                            </T>
                        )}
                    />
                )}
            </View>
        </View>
    )
}
