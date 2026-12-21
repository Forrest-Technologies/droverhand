import { Pending } from './Feedback'
import React, { useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { modelLimit, nameLimit } from './botDefinition'
import { CreateBotError } from './botDefinitionHandlers'
import { useBackAction } from './bridge'
import { failure, type Bot, type Connection, type Request, type Thread } from './client'
import Connections from './Connections'
import ModelPicker from './ModelPicker'
import { useTheme } from './theme'
import { Button, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    space: string
    later: () => void
    started: (crew: Bot[], thread: Thread) => void
}

function instructions(name: string) {
    return [
        `You are ${name}, the lead of this person's crew of bots: their chief of staff. Take what they ask and do what you can yourself.`,
        'When a job would be better done by a bot of its own, or the person asks for one, and you have crew tools, make it beneath you: give it a name, say in two sentences what it is for, and write its instructions. The person is asked to approve each bot before it exists.',
        'A new bot starts with few tools, so say which tools it still needs and the person can allow them.',
        'If you have no crew tools, name the bot, say what it is for and which tools it needs, and the person can add it beneath you.',
        'Answer plainly and keep it short unless asked for more.',
    ].join(' ')
}

export default function FirstBot({ request, space, later, started }: Props) {
    const c = useTheme()
    const [connection, setConnection] = useState<Connection>()
    const [name, setName] = useState('')
    const [model, setModel] = useState('')
    const [picking, pick] = useState(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [bot, setBot] = useState<string>()
    const key = useRef<string>(undefined)
    const pending = useRef(false)
    const valid = !!name.trim() && !!model.trim()

    function back() {
        if (pending.current) return
        if (picking) pick(false)
        else if (!connection || bot) later()
        else {
            setConnection(undefined)
            setError('')
        }
    }
    useBackAction(true, back)

    async function start() {
        if (!connection || pending.current || !valid) return
        pending.current = true
        setBusy(true)
        setError('')
        let id = bot
        try {
            if (!id) {
                key.current ??= await request<string>('newBot')
                const made = await request<{ summary: { id: string } }>('makeBot', {
                    key: key.current,
                    name: name.trim(),
                    instructions: instructions(name.trim()),
                    connection: connection.id,
                    model: model.trim(),
                    parent: null,
                })
                id = made.summary.id
                setBot(id)
            }
            const [crew, thread] = await Promise.all([
                request<Bot[]>('bots'),
                request<Thread>('open', { bot: id }),
            ])
            started(crew, thread)
        } catch (error) {
            // A definition read can fail after creation. Never create again to retry opening chat.
            if (error instanceof CreateBotError) {
                key.current = error.requestId ?? undefined
                if (error.botId) {
                    id = error.botId
                    setBot(id)
                }
            }
            setError(id ? 'Your bot was saved. Try opening the chat again.' : failure(error))
        } finally {
            pending.current = false
            setBusy(false)
        }
    }

    if (!connection)
        return (
            <View style={s.fill}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <View style={s.fill}>
                        <T kind="name">Set up your first bot</T>
                    </View>
                    <Button title="Finish later" press={later} />
                </View>
                <Connections
                    request={request}
                    space={space}
                    manage
                    onReady={(ready) => {
                        setConnection(ready)
                        setModel(ready.defaultModel ?? '')
                    }}
                />
            </View>
        )
    if (picking)
        return (
            <ModelPicker
                request={request}
                connection={connection.id}
                model={model}
                close={back}
                choose={(value) => {
                    setModel(value)
                    pick(false)
                }}
            />
        )
    return (
        <ScrollView
            keyboardShouldPersistTaps="handled"
            contentContainerStyle={[s.page, { maxWidth: s.dialog.maxWidth, flexGrow: 1, justifyContent: 'center' }]}
        >
            <T kind="title">{bot ? 'Open your first chat' : 'Create your first bot'}</T>
            {bot ? (
                <T one>{name.trim()}</T>
            ) : (
                <>
                    <T>This bot leads your crew. Bots it creates appear beneath it.</T>
                    <View style={s.group}>
                        <T kind="name">Bot name</T>
                        <Input
                            label="Bot name"
                            placeholder=""
                            maxLength={nameLimit}
                            value={name}
                            onChangeText={setName}
                            editable={!busy}
                        />
                    </View>
                    <View style={s.group}>
                        <View style={s.row}>
                            <View style={s.fill}>
                                <T kind="name">Model identifier</T>
                                <T kind="sub" one>{connection.name}</T>
                            </View>
                            <Button title="Choose model" disabled={busy} press={() => pick(true)} />
                        </View>
                        <Input
                            label="Model identifier"
                            placeholder=""
                            autoCapitalize="none"
                            autoCorrect={false}
                            maxLength={modelLimit}
                            value={model}
                            onChangeText={setModel}
                            editable={!busy}
                            returnKeyType="go"
                            onSubmitEditing={start}
                        />
                    </View>
                </>
            )}
            {!!error && <Problem text={error} />}
            {busy && <Pending />}
            <Button
                primary
                title={bot ? (busy ? 'Opening chat…' : 'Open chat') : (busy ? 'Creating bot…' : 'Create bot')}
                disabled={busy || !valid}
                press={start}
            />
            <Button title={bot ? 'Go to chats' : 'Change connection'} disabled={busy} press={back} />
        </ScrollView>
    )
}
