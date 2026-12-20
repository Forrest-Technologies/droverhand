import React, { useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { failure, type Request } from './client'
import type { DecisionModel, DecisionModelState, DecisionModelTest } from './decisionModel'
import { fastUseBlock } from './decisionModelForm'
import DecisionModelEditor from './DecisionModelEditor'
import { useOptions } from './EditorChoices'
import { useTheme } from './theme'
import { Button, Problem, SettingSwitch, T, s } from './ui'

type Props = { request: Request; manage: boolean; space: string; back: () => void }

export default function DecisionModelSettings({ request, manage, space, back }: Props) {
    const c = useTheme()
    const read = useOptions<DecisionModelState>(request, 'decisionModel', {})
    const [editing, edit] = useState<'model' | 'key'>()
    const [working, work] = useState('')
    const [problem, report] = useState('')
    const [confirm, ask] = useState(false)
    const [test, setTest] = useState<DecisionModelTest>()
    const [updated, setUpdated] = useState<DecisionModelState>()
    const pending = useRef(false)
    const state = updated ?? read.data
    const connection = state?.connection
    const offered = state?.kinds.find((item) => item.kind === connection?.kind)
    const initial = offered ?? state?.kinds[0]
    const busy = !!working
    const count = state?.judgedRules ?? 0
    const rules = count === 1 ? '1 enabled rule' : `${count} enabled rules`

    function open(action: 'model' | 'key' | 'remove') {
        report('')
        if (action === 'remove') ask(true)
        else edit(action)
    }

    function saved(connection: DecisionModel) {
        if (state) setUpdated({ ...state, connection })
        setTest(undefined)
        edit(undefined)
    }

    async function run(action: 'test' | 'remove' | 'fast') {
        if (!manage || !state || pending.current) return
        if (action === 'test' && !offered) return
        if (action === 'remove' && (!connection || !confirm)) return
        if (action === 'fast' && !state.fastComputerUse && fastUseBlock(state)) return
        pending.current = true
        report('')
        ask(false)
        work({ test: 'Testing connection…', remove: 'Removing decision model…', fast: 'Saving preference…' }[action])
        try {
            if (action === 'test') {
                setTest(undefined)
                const result = await request<DecisionModelTest>('testDecisionModel')
                setTest(result)
                setUpdated({ ...state, connection: result.connection })
            } else if (action === 'remove') {
                await request('removeDecisionModel')
                setTest(undefined)
                setUpdated({ ...state, connection: null })
            } else {
                const result = await request<{ enabled: boolean }>('setFastComputerUse', { enabled: !state.fastComputerUse })
                setUpdated({ ...state, fastComputerUse: result.enabled })
            }
        } catch (error) {
            report(action === 'test' ? 'Couldn’t run the test. ' + failure(error) : failure(error))
        } finally {
            pending.current = false
            work('')
        }
    }

    if (manage && editing && initial && state) {
        return (
            <DecisionModelEditor
                request={request}
                state={state}
                initial={initial}
                rekey={editing === 'key'}
                cancel={() => edit(undefined)}
                saved={saved}
            />
        )
    }

    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button title="All connections" icon="‹" disabled={busy} press={back} />
                <View style={s.fill}>
                    <T kind="name">Decision model</T>
                    <T kind="sub" one>{space}</T>
                </View>
                <Button
                    title="Reload decision model"
                    icon="↻"
                    disabled={busy || read.loading}
                    press={() => {
                        ask(false)
                        report('')
                        setUpdated(undefined)
                        setTest(undefined)
                        read.refresh()
                    }}
                />
            </View>
            <ScrollView contentContainerStyle={s.page}>
                {read.loading ? <T>Loading decision model…</T> : read.notice}
                {state && (
                    <>
                        {connection ? (
                            <SavedModel connection={connection} offered={!!offered} test={test} />
                        ) : (
                            <T>No decision model is connected to this space.</T>
                        )}
                        {!initial && (
                            <T>This server offers no decision models. Ask the server operator to enable a provider.</T>
                        )}
                        {!manage && <T kind="sub">Only space owners and admins can change or test this connection.</T>}
                        {!!problem && <Problem text={problem} />}
                        {busy ? (
                            <View accessibilityLiveRegion="polite"><T>{working}</T></View>
                        ) : manage && confirm && connection ? (
                            <View style={[s.panel, { backgroundColor: c.panel }]}>
                                <T kind="name">
                                    {connection.hasKey ? 'Remove the decision model and its saved key?' : 'Remove the decision model?'}
                                </T>
                                <T>{count
                                    ? `${rules} will lose access to this model. Sentence checks will count as unsure.`
                                    : 'No enabled rules depend on this model.'}</T>
                                {state.fastComputerUse && <T>Fast computer use will stay on but needs a ready model.</T>}
                                <View style={[s.row, { flexWrap: 'wrap' }]}>
                                    <Button title="Cancel" press={() => ask(false)} />
                                    <Button title="Confirm removal" press={() => run('remove')}>
                                        <T color={c.error}>Confirm removal</T>
                                    </Button>
                                </View>
                            </View>
                        ) : manage && (
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                {offered && <Button primary title="Test connection" press={() => run('test')} />}
                                {initial && (
                                    <Button
                                        primary={!offered}
                                        title={connection ? 'Change decision model' : 'Connect decision model'}
                                        press={() => open('model')}
                                    />
                                )}
                                {offered && (
                                    <Button
                                        title={connection?.hasKey ? 'Replace key' : 'Add key'}
                                        press={() => open('key')}
                                    />
                                )}
                                {connection && (
                                    <Button title="Remove decision model" press={() => open('remove')}>
                                        <T color={c.error}>Remove decision model</T>
                                    </Button>
                                )}
                            </View>
                        )}
                        {!confirm && (
                            <>
                                <View style={s.group}>
                                    <T kind="name">Sentence rules</T>
                                    <T>
                                        {state.judgedRulesAllowed
                                            ? `${rules} in this space ${count === 1 ? 'depends' : 'depend'} on the decision model.`
                                            : 'This server does not allow the model to check sentence rules.'}
                                    </T>
                                </View>
                                <FastComputerUse
                                    state={state}
                                    manage={manage}
                                    busy={busy}
                                    toggle={() => run('fast')}
                                />
                            </>
                        )}
                    </>
                )}
            </ScrollView>
        </View>
    )
}

function SavedModel({ connection, offered, test }: {
    connection: DecisionModel
    offered: boolean
    test?: DecisionModelTest
}) {
    const c = useTheme()
    const status = connection.status === 'ready' ? 'Ready'
        : connection.status === 'failed' ? 'Test failed' : 'Awaiting a connection test'
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">{connection.displayName}</T>
            <T one select kind="mono">{connection.model}</T>
            {!!connection.address && <T one select kind="mono">{connection.address}</T>}
            {!!connection.accountId && (
                <View style={s.row}>
                    <T kind="sub">Account ID</T>
                    <View style={s.fill}><T one select kind="mono">{connection.accountId}</T></View>
                </View>
            )}
            <T kind="sub">{connection.hasKey ? 'Key saved' : 'No key saved'}</T>
            {connection.inputPricePerMillion != null && (
                <T kind="sub">{connection.inputPricePerMillion} USD per million input tokens</T>
            )}
            {!offered ? (
                <T color={c.error}>This server no longer offers the saved provider.</T>
            ) : (
                <View accessibilityLiveRegion="polite">
                    <T color={connection.status === 'failed' ? c.error : c.ink}>
                        {status}
                    </T>
                    {test ? (
                        <T color={test.succeeded ? c.ink : c.error}>
                            {!test.succeeded && connection.status !== 'failed' ? 'Test unsuccessful. ' : ''}
                            {test.message}
                        </T>
                    ) : !!connection.lastError && <T color={c.error}>{connection.lastError}</T>}
                    {!!connection.testedAt && (
                        <T kind="sub">Last tested {new Date(connection.testedAt).toLocaleString()}</T>
                    )}
                </View>
            )}
        </View>
    )
}

function FastComputerUse({ state, manage, busy, toggle }: {
    state: DecisionModelState
    manage: boolean
    busy: boolean
    toggle: () => void
}) {
    const block = fastUseBlock(state)
    return (
        <View style={s.group}>
            <View style={s.row}>
                <View style={s.fill}><T kind="name">Fast computer use</T></View>
                {manage && (!block || state.fastComputerUse) ? (
                    <SettingSwitch
                        accessibilityLabel="Fast computer use"
                        value={state.fastComputerUse}
                        disabled={busy}
                        onValueChange={toggle}
                    />
                ) : <T>{state.fastComputerUse ? 'On' : 'Off'}</T>}
            </View>
            {!!block && (
                <View accessibilityLiveRegion="polite">
                    <T>{state.fastComputerUse ? 'Paused. ' : ''}{block}</T>
                </View>
            )}
            <T kind="sub">
                When on, bots with screen access can use this space’s decision model to choose
                screen actions. The decision model’s provider can receive screen text and
                permitted screenshots. Each action still needs the bot’s screen permission and
                your approval. Turning it off stops new plans.
            </T>
        </View>
    )
}
