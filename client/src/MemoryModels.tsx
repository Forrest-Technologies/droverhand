import React, { useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { ConfirmationBody, actions } from './AutomationControls'
import type { ModelInfo } from './catalog'
import { failure, type Connection, type Request } from './client'
import { Choices, useOptions } from './EditorChoices'
import { Pending, Recovery } from './Feedback'
import { ApiError } from './http'
import {
    memoryConnections, memoryKeys, memoryModelProblem, memoryPrivacy, memoryUses, memoryUseWords, noMemoryAddress,
    type MemoryModel, type MemoryModels, type MemoryModelSaved, type MemoryUse,
} from './memoryModels'
import { modelChoices } from './modelChoice'
import ModelPicker from './ModelPicker'
import { ScreenModal, useSettings } from './ScreenNavigation'
import { useServiceAction } from './ServiceScreen'
import { useTheme } from './theme'
import { Button, Row, T, s } from './ui'
import { useLoaded } from './useLoaded'

type Props = { request: Request; manage: boolean; space: string }

/** The row is for the server owner. The server answers everyone else, and a server without memory, with a 404. */
export default function MemoryModelsSetting(props: Props) {
    const { request } = props
    const { panel, choose: show } = useSettings()
    const loaded = useLoaded('memory models', () => request<MemoryModels>('memoryModels'))
    const hidden = !loaded.value && (loaded.waiting || refused(loaded.problem))
    return (
        <>
            {!hidden && <Row title="Memory models" detail="Models a memory service may use" press={() => show('memoryModels')} />}
            {panel === 'memoryModels' && <Panel {...props} loaded={loaded} close={() => show()} />}
        </>
    )
}

function refused(problem: unknown) {
    return problem instanceof ApiError && problem.status === 404
}

function Panel({ request, manage, space, loaded, close }: Props & {
    loaded: ReturnType<typeof useLoaded<MemoryModels>>
    close: () => void
}) {
    const c = useTheme()
    const [saved, save] = useState<MemoryModels>()
    const [choosing, choose] = useState<MemoryUse>()
    const [stopping, stop] = useState<MemoryUse>()
    const action = useServiceAction()
    const models = saved ?? loaded.value
    function leave() {
        if (action.busy) return
        if (stopping) stop(undefined)
        else if (choosing) choose(undefined)
        else {
            // The settings row keeps the first answer, so it asks again after a change.
            if (saved) loaded.retry()
            close()
        }
    }
    function turnOff(use: MemoryUse) {
        void action.run('Turning off…', async () => {
            await request('turnOffMemoryModel', { use })
            return request<MemoryModels>('memoryModels')
        }, value => {
            save(value)
            stop(undefined)
        }, failure)
    }
    const words = choosing && memoryUseWords[choosing]
    return (
        <ScreenModal visible accessibilityLabel="Memory models" onRequestClose={leave}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title={choosing ? 'Back to memory models' : 'Close memory models'} icon={choosing ? '‹' : '×'}
                        disabled={action.busy} press={leave} />
                    <View style={s.fill}>
                        <T kind="name">{words?.title ?? 'Memory models'}</T>
                        <T one kind="sub">{choosing ? space : 'This server'}</T>
                    </View>
                </View>
                {stopping ? (
                    <ConfirmationBody title={`Turn off the ${memoryUseWords[stopping].title.toLowerCase()}?`}
                        summary="The memory service can no longer use it. What it already stored stays."
                        action="Turn off" danger busy={action.busy} cancel={() => stop(undefined)}
                        confirm={() => turnOff(stopping)}>{action.feedback}</ConfirmationBody>
                ) : choosing && models ? (
                    <Chooser {...{ request, space, action }} use={choosing} current={models[choosing]}
                        saved={value => {
                            save(value)
                            choose(undefined)
                        }} />
                ) : (
                    <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
                        {models ? <>
                            <T>{memoryPrivacy}</T>
                            <T kind="sub">{memoryKeys}</T>
                            {!models.listening && <T>{noMemoryAddress}</T>}
                            {!manage && <T>To choose a model, switch to a space you own or administer.</T>}
                            {memoryUses.map(use => (
                                <Chosen key={use} use={use} chosen={models[use]} choose={manage ? () => choose(use) : undefined}
                                    stop={() => stop(use)} />
                            ))}
                        </> : loaded.waiting ? <Pending>Loading memory models…</Pending>
                            : refused(loaded.problem) ? <T>{failure(loaded.problem)}</T>
                            : <Recovery text={failure(loaded.problem)} action={{ title: 'Try again', press: loaded.retry }} />}
                    </ScrollView>
                )}
            </SafeAreaView>
        </ScreenModal>
    )
}

function Chosen({ use, chosen, choose, stop }: {
    use: MemoryUse
    chosen: MemoryModel | null
    choose?: () => void
    stop: () => void
}) {
    const c = useTheme()
    const { title, job } = memoryUseWords[use]
    const name = title.toLowerCase()
    const problem = memoryModelProblem(use, chosen)
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">{title}</T>
            <T kind="sub">{job}</T>
            {chosen && <T one select kind="mono">{chosen.model}</T>}
            {chosen?.connectionName && <T kind="sub">{chosen.connectionName} in {chosen.spaceName}</T>}
            {!!chosen?.dimensions && <T kind="sub">Vector size {chosen.dimensions}</T>}
            {!!problem && <T color={chosen ? c.error : undefined}>{problem}</T>}
            <View style={actions}>
                {choose && <Button title={(chosen ? 'Change ' : 'Choose ') + name} press={choose} />}
                {!!chosen?.connectionId && <Button title={'Turn off ' + name} destructive press={stop} />}
            </View>
        </View>
    )
}

function Chooser({ request, space, use, current, action, saved }: {
    request: Request
    space: string
    use: MemoryUse
    current: MemoryModel | null
    action: ReturnType<typeof useServiceAction>
    saved: (models: MemoryModels) => void
}) {
    const c = useTheme()
    const connections = useOptions<Connection[]>(request, 'connections', {})
    const [connection, pick] = useState(current?.connectionId ?? '')
    const [model, name] = useState(current?.connectionId ? current.model : '')
    const [confirm, ask] = useState('')
    const offered = connections.data && memoryConnections(connections.data)
    const source = offered?.find(item => item.id === connection)
    const catalog = useOptions<ModelInfo[]>(request, 'catalog', source ? { connection: source.id } : null)
    function send(agreed: boolean) {
        void action.run('Saving model…',
            () => request<MemoryModelSaved>('chooseMemoryModel', { use, connection, model, confirm: agreed }),
            result => 'confirm' in result ? ask(result.confirm) : saved(result.models), failure)
    }
    if (confirm) return (
        <ConfirmationBody title="Change the embedding model?" summary={confirm} action="Change model" busy={action.busy}
            cancel={() => ask('')} confirm={() => send(true)}>{action.feedback}</ConfirmationBody>
    )
    return (
        <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
            <T>{memoryUseWords[use].job}</T>
            <T>{memoryPrivacy}</T>
            {connections.notice}
            {offered?.length === 0 && <T>{space} has no connection with an API key. Add one in Connections first.</T>}
            {!!offered?.length && (
                <Choices title="Model connection" value={connection} disabled={action.busy}
                    items={offered.map(item => ({ value: item.id, label: item.name }))}
                    choose={id => {
                        if (id === connection) return
                        pick(id)
                        name('')
                    }} />
            )}
            {source && (
                <ModelPicker label="Model" typed rows={modelChoices(catalog.data ?? [])} value={model || undefined}
                    loading={catalog.loading} notice={catalog.notice} disabled={action.busy} request={request}
                    connection={source.id} choose={name} />
            )}
            {use === 'embedding' && <T kind="sub">Saving sends one word to the provider to learn the vector size of the model.</T>}
            {action.feedback}
            <View style={actions}>
                <Button title="Save model" primary disabled={action.busy || !source || !model} press={() => send(false)} />
            </View>
        </ScrollView>
    )
}
