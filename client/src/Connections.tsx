import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, ScrollView, View } from 'react-native'
import { failure, type Request, type Connection } from './client'
import { filterCatalog, supported, type ConnectedTool, type ModelInfo, type ToolSource } from './catalog'
import { Button, Icon, Input, Problem, Row, T, s } from './ui'
import { useTheme } from './theme'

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
export default function Connections({
    request,
    space,
    manage,
}: {
    request: Request
    space: string
    manage: boolean
}) {
    const c = useTheme()
    const [tools, chooseTools] = useState(false),
        [sources, setSources] = useState<Source[]>([])
    const [source, select] = useState<Source>(),
        [entry, show] = useState<Entry>()
    const [entries, setEntries] = useState<Entry[]>([]),
        [query, search] = useState('')
    const [busy, setBusy] = useState(true),
        [error, setError] = useState(''),
        [retry, reload] = useState(0)
    useEffect(() => {
        let live = true
        setBusy(true)
        setError('')
        search('')
        const task = source
            ? request<Entry[]>(tools ? 'connectionTools' : 'catalog', { connection: source.id }).then(
                  (v) => {
                      if (live) setEntries(v)
                  },
              )
            : request<Source[]>(tools ? 'toolConnections' : 'connections').then((v) => {
                  if (live) setSources(v)
              })
        task.catch((e) => {
            if (live) setError(failure(e))
        }).finally(() => {
            if (live) setBusy(false)
        })
        return () => {
            live = false
        }
    }, [source, tools, retry, request])
    const [confirm, ask] = useState(false),
        [fetching, setFetching] = useState(false),
        [problem, report] = useState('')
    async function fetchCatalog() {
        if (!source || fetching || !confirm || !manage || tools) return
        setFetching(true)
        report('')
        ask(false)
        try {
            const response = await request<{ succeeded: boolean; models: ModelInfo[] }>('fetchCatalog', {
                connection: source.id,
            })
            if (response.succeeded) {
                setEntries(response.models)
                search('')
            } else report('The provider couldn’t return a catalog. The saved list is still available.')
        } catch (e) {
            report(failure(e))
        } finally {
            setFetching(false)
        }
    }
    const term = query.trim().toLowerCase()
    const results = tools
        ? (entries as ConnectedTool[]).filter((v) =>
              [v.name, v.title, v.description].some((txt) => txt?.toLowerCase().includes(term)),
          )
        : filterCatalog(entries as ModelInfo[], term)
    const picker = (asTools: boolean) => {
        if (tools !== asTools) {
            setSources([])
            setEntries([])
            search('')
            chooseTools(asTools)
        }
    }
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                {!!source && (
                    <Button
                        title={entry ? 'Back to catalog' : 'All connections'}
                        icon="‹"
                        disabled={fetching}
                        press={() => {
                            report('')
                            ask(false)
                            if (entry) show(undefined)
                            else {
                                setEntries([])
                                select(undefined)
                            }
                        }}
                    />
                )}
                <View style={s.fill}>
                    <T kind={source ? 'name' : 'title'} one>
                        {source?.name || 'Connections'}
                    </T>
                    <T kind="sub" one>
                        {space}
                    </T>
                </View>
                {!entry && (
                    <Button
                        title="Reload saved connections"
                        icon="↻"
                        disabled={busy || fetching}
                        press={() => reload((v) => v + 1)}
                    />
                )}
            </View>
            <View style={[s.fill, { width: '100%', maxWidth: 730, alignSelf: 'center' }]}>
                {!source && (
                    <View style={[s.row, { padding: 12 }]}>
                        {[false, true].map((value) => (
                            <Button
                                key={String(value)}
                                active={tools === value}
                                title={value ? 'Tools' : 'Models'}
                                style={s.fill}
                                press={() => picker(value)}
                            />
                        ))}
                    </View>
                )}
                {error ? (
                    <Problem text={error} retry={() => reload((v) => v + 1)} />
                ) : busy ? (
                    <ActivityIndicator color={c.live} />
                ) : entry ? (
                    <Facts entry={entry} />
                ) : !source ? (
                    <FlatList
                        data={sources}
                        contentContainerStyle={s.inset}
                        keyExtractor={(v) => v.id}
                        renderItem={({ item }) => (
                            <Row
                                title={item.name}
                                face={<Icon name="Connections" color={c.live} />}
                                detail={friendly('kind' in item ? item.kind : item.trust)}
                                tag={friendly(item.status)}
                                press={() => select(item)}
                            />
                        )}
                        ListEmptyComponent={
                            <T>
                                {tools
                                    ? 'No tool connections in this space.'
                                    : 'No model connections in this space.'}
                            </T>
                        }
                    />
                ) : (
                    <>
                        <View style={s.inset}>
                            <T kind="name">{'kind' in source ? 'Saved models' : 'Connected tools'}</T>
                            {'kind' in source ? (
                                <>
                                    {!!source.defaultModel && (
                                        <View>
                                            <T kind="sub">Default model</T>
                                            <T one kind="mono">
                                                {source.defaultModel}
                                            </T>
                                        </View>
                                    )}
                                    {!!source.lastCheckedAt && (
                                        <T kind="sub">
                                            Last checked{' '}
                                            {new Date(source.lastCheckedAt).toLocaleString()}
                                        </T>
                                    )}
                                </>
                            ) : (
                                <>
                                    <T>Trust: {friendly(source.trust)}</T>
                                    <T>Sign-in scope: {friendly(source.signInScope)}</T>
                                    {!!source.lastListedAt && (
                                        <T kind="sub">
                                            Last listed {new Date(source.lastListedAt).toLocaleString()}
                                        </T>
                                    )}
                                </>
                            )}
                            {manage && !tools && (
                                <>
                                    {fetching ? (
                                        <ActivityIndicator
                                            accessibilityLabel="Fetching models"
                                            color={c.live}
                                        />
                                    ) : confirm ? (
                                        <View style={[s.panel, { backgroundColor: c.panel }]}>
                                            <T>
                                                Contact {source.name} to update the saved list of models
                                                for this space?
                                            </T>
                                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                <Button title="Cancel" press={() => ask(false)} />
                                                <Button
                                                    title="Fetch models"
                                                    primary
                                                    press={fetchCatalog}
                                                />
                                            </View>
                                        </View>
                                    ) : (
                                        <Button
                                            title="Update from provider"
                                            press={() => {
                                                report('')
                                                ask(true)
                                            }}
                                        />
                                    )}
                                    {!!problem && <Problem text={problem} />}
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
                        <FlatList
                            data={results as Entry[]}
                            contentContainerStyle={{ paddingHorizontal: 14, paddingBottom: 12 }}
                            keyboardShouldPersistTaps="handled"
                            keyExtractor={(v) => ('model' in v ? v.model : v.id)}
                            renderItem={({ item }) =>
                                'model' in item ? (
                                    <Row
                                        title={modelLabel(item)}
                                        detail={supported(item).join(', ') || friendly(item.state)}
                                        press={fetching ? undefined : () => show(item)}
                                    />
                                ) : (
                                    <Row
                                        title={item.title || item.name}
                                        detail={item.description}
                                        tag={item.needsReview ? 'Needs review' : friendly(item.state)}
                                        press={fetching ? undefined : () => show(item)}
                                    />
                                )
                            }
                            ListEmptyComponent={
                                <T>
                                    {term
                                        ? 'No matches.'
                                        : tools
                                          ? 'No tools are listed.'
                                          : 'No models are saved in this catalog.'}
                                </T>
                            }
                        />
                    </>
                )}
            </View>
        </View>
    )
}
