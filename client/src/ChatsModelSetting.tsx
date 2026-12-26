import React, { useMemo, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import {
    chatsModelTitle, newChatRows, offeredModel, settingRows, type ChatsModel, type NamedModel, type OfferedModels,
} from './chatsModel'
import { failure, type Request } from './client'
import type { ConversationModelOption } from './conversationModel'
import { Pending, Recovery } from './Feedback'
import { conversationKey } from './modelChoice'
import ModelPicker, { ModelChooser } from './ModelPicker'
import { factsOf } from './modelFacts'
import { ScreenModal, useSettings } from './ScreenNavigation'
import { useServiceAction } from './ServiceScreen'
import { layout, useTheme } from './theme'
import { Button, Row, T, s } from './ui'
import { useLoaded } from './useLoaded'

type Props = { request: Request; manage: boolean; space: string }

export default function ChatsModelSetting(props: Props) {
    const { panel, choose: show } = useSettings()
    return (
        <>
            <Row title={chatsModelTitle} detail="What New chat uses" press={() => show('chatsModel')} />
            {panel === 'chatsModel' && <Panel {...props} close={() => show()} />}
        </>
    )
}

function Panel({ request, manage, space, close }: Props & { close: () => void }) {
    const c = useTheme()
    const loaded = useLoaded('chats model', () => request<ChatsModel>('chatsModel'))
    const [saved, save] = useState<ChatsModel>()
    const action = useServiceAction()
    const state = saved ?? loaded.value
    return (
        <ScreenModal visible accessibilityLabel={chatsModelTitle} onRequestClose={() => { if (!action.busy) close() }}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title="Close model for your chats" icon="×" disabled={action.busy} press={close} />
                    <View style={s.fill}>
                        <T kind="name">{chatsModelTitle}</T>
                        <T one kind="sub">{space}</T>
                    </View>
                </View>
                <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
                    {!state ? loaded.waiting ? <Pending>Loading the model for your chats…</Pending>
                        : <Recovery text={failure(loaded.problem)} action={{ title: 'Try again', press: loaded.retry }} />
                    : !state.current && !state.chosen ? <T>Connect a model in Connections first.</T> : <>
                        <T>Everyone’s own chats in this space use this model, unless someone chooses another in a chat.</T>
                        {manage ? <Choosing {...{ request, state, action }} save={save} /> : <>
                            <T kind="name">{(state.chosen ?? state.current)!.name}</T>
                            <T kind="sub">Only space owners and admins can change this model.</T>
                        </>}
                        {action.feedback}
                    </>}
                </ScrollView>
            </SafeAreaView>
        </ScreenModal>
    )
}

function Choosing({ request, state, action, save }: {
    request: Request
    state: ChatsModel
    action: ReturnType<typeof useServiceAction>
    save: (state: ChatsModel) => void
}) {
    const { offered, facts, ...list } = useOffered(request, state.byDefault ?? state.current)
    const rows = useMemo(() => offered ? settingRows(state, offered, facts) : [], [state, offered, facts])
    const { chosen } = state
    return (
        <ModelPicker label="Model" rows={rows} {...list} request={request} disabled={action.busy}
            value={offered && !chosen ? '' : conversationKey(chosen?.model, chosen?.modelConnectionId)}
            name={chosen?.name}
            choose={key => {
                const model = offered && offeredModel(offered, key)
                void action.run('Saving model…', () => request<ChatsModel>('setChatsModel', {
                    model: model?.model, connection: model?.connectionId,
                }), save, failure)
            }} />
    )
}

/** The models a new chat can start with. Nothing is made on the server until the first message or file. */
export function NewChatModel({ request, current, chosen, choose, close }: {
    request: Request
    current: NamedModel
    chosen?: ConversationModelOption
    choose: (model?: ConversationModelOption) => void
    close: () => void
}) {
    const { offered, facts, ...list } = useOffered(request, current)
    const rows = useMemo(() => offered ? newChatRows(current, offered, facts) : [], [current, offered, facts])
    return (
        <ModelChooser label="Model for this chat" rows={rows} {...list} request={request} close={close}
            value={conversationKey(chosen?.model, chosen?.connectionId)}
            choose={key => choose(offered && offeredModel(offered, key))} />
    )
}

const noFacts: ReadonlyMap<string, string[]> = new Map()

function useOffered(request: Request, first: NamedModel | null) {
    const loaded = useLoaded('models', async () => {
        const offered = await request<OfferedModels>('spaceModels')
        return { offered, facts: await factsOf(request, [first?.modelConnectionId, ...offered.models.map(m => m.connectionId)]) }
    })
    const { offered, facts = noFacts } = loaded.value ?? {}
    return {
        offered,
        facts,
        loading: loaded.waiting && !offered,
        notice: loaded.problem
            ? <Recovery text={failure(loaded.problem)} action={{ title: 'Try again', press: loaded.retry }} /> : null,
        footer: offered?.unavailable.map(({ connectionId, name, problem }) => (
            <View key={connectionId} style={{ paddingVertical: layout.gap }}>
                <T>{name}</T>
                <T kind="sub">{problem}</T>
            </View>
        )),
    }
}
