import { Pending } from './Feedback'
import React, { useMemo, useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { nameLimit } from './botDefinition'
import { CreateBotError } from './botDefinitionHandlers'
import { SandboxGrantError, type StagedGrants } from './botSandbox'
import { useBackAction } from './bridge'
import type { ModelInfo } from './catalog'
import { failure, type Bot, type Connection, type Request, type Thread } from './client'
import Connections from './Connections'
import { useOptions } from './EditorChoices'
import { firstComputer } from './firstComputer'
import { modelChoices } from './modelChoice'
import ModelPicker from './ModelPicker'
import type { Sandbox } from './SandboxAccess'
import { layout, useTheme } from './theme'
import { Button, Face, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    space: string
    later: () => void
    started: (crew: Bot[], thread: Thread, computer: boolean) => void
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
    const catalog = useOptions<ModelInfo[]>(request, 'catalog', connection ? { connection: connection.id } : null)
    const models = useMemo(() => modelChoices(catalog.data ?? []), [catalog.data])
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [bot, setBot] = useState<string>()
    const [computer, setComputer] = useState<boolean>()
    const [remaining, setRemaining] = useState<StagedGrants>()
    const sandbox = useOptions<Sandbox>(request, 'sandbox', bot && computer === undefined ? { bot } : null)
    const offer = sandbox.data && firstComputer(sandbox.data)
    const key = useRef<string>(undefined)
    const pending = useRef(false)
    const valid = !!name.trim() && !!model.trim()

    function back() {
        if (pending.current) return
        if (!connection || bot) later()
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
        try {
            key.current ??= await request<string>('newBot')
            const made = await request<{ summary: { id: string } }>('makeBot', {
                key: key.current,
                name: name.trim(),
                instructions: instructions(name.trim()),
                connection: connection.id,
                model: model.trim(),
                parent: null,
            })
            setBot(made.summary.id)
        } catch (error) {
            // A definition read can fail after creation. The computer step reads it again.
            if (error instanceof CreateBotError) {
                key.current = error.requestId ?? undefined
                if (error.botId) return setBot(error.botId)
            }
            setError(failure(error))
        } finally {
            pending.current = false
            setBusy(false)
        }
    }

    async function turnOnComputer() {
        if (!bot || !offer?.command || !sandbox.data || pending.current) return
        pending.current = true
        setBusy(true)
        setError('')
        try {
            if (remaining) await request('retrySandboxGrants', { bot, remaining })
            else await request('saveSandbox', {
                bot,
                saved: sandbox.data.definition.saved,
                sandboxPolicy: 'private',
                network: 'off',
                desktop: false,
                stagedGrants: { [offer.command]: 'ask' },
            })
        } catch (error) {
            if (error instanceof SandboxGrantError) {
                setRemaining(error.remaining)
                setError('Computer settings saved. Try again to let your bot ask to run commands.')
            } else setError(failure(error))
            return
        } finally {
            pending.current = false
            setBusy(false)
        }
        await openChat(true)
    }

    async function openChat(enabled: boolean) {
        if (!bot || pending.current) return
        pending.current = true
        setComputer(enabled)
        setBusy(true)
        setError('')
        try {
            const [crew, thread] = await Promise.all([
                request<Bot[]>('bots'),
                request<Thread>('open', { bot }),
            ])
            started(crew, thread, enabled)
        } catch {
            setError('Your bot was saved. Try opening the chat again.')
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
    return (
        <ScrollView
            keyboardShouldPersistTaps="handled"
            contentContainerStyle={[s.page, s.entry]}
        >
            <Face size={layout.crewPortrait} />
            {bot && computer === undefined ? (
                <>
                    <T kind="title">{offer?.command ? 'Give your bot a computer?' : 'Your bot is ready'}</T>
                    <T one>{name.trim()}</T>
                    {sandbox.loading ? <Pending>Checking computer access…</Pending> : sandbox.notice}
                    {offer?.notice && (offer.retry
                        ? <Problem text={offer.notice} retry={sandbox.refresh} />
                        : <T>{offer.notice}</T>)}
                    {offer?.command && (
                        <T>
                            Your bot can run commands on a private computer after you approve them.
                            It starts on first use with no internet access or desktop.
                        </T>
                    )}
                    {!!error && <Problem text={error} />}
                    {offer?.command && (
                        <Button
                            primary
                            title={busy ? 'Setting up…' : remaining ? 'Retry command access' : 'Turn on computer'}
                            disabled={busy}
                            press={turnOnComputer}
                        />
                    )}
                    <Button
                        primary={!offer?.command}
                        title={offer?.command && !remaining ? 'Continue without a computer' : 'Open chat'}
                        disabled={busy}
                        press={() => openChat(false)}
                    />
                </>
            ) : bot ? (
                <>
                    <T kind="title">Open your first chat</T>
                    <T one>{name.trim()}</T>
                    {!!error && <Problem text={error} />}
                    <Button
                        primary
                        title={busy ? 'Opening chat…' : 'Open chat'}
                        disabled={busy}
                        press={() => openChat(!!computer)}
                    />
                    <Button title="Go to chats" disabled={busy} press={back} />
                </>
            ) : (
                <>
                    <T kind="title">Create your first bot</T>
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
                        <ModelPicker
                            label="Model"
                            typed
                            rows={models}
                            value={model || undefined}
                            loading={catalog.loading}
                            notice={catalog.notice}
                            disabled={busy}
                            request={request}
                            connection={connection.id}
                            choose={setModel}
                        />
                        <T kind="sub" one>From {connection.name}</T>
                    </View>
                    {!!error && <Problem text={error} />}
                    <Button primary title={busy ? 'Creating bot…' : 'Create bot'} disabled={busy || !valid} press={start} />
                    <Button title="Change connection" disabled={busy} press={back} />
                </>
            )}
            {busy && <Pending />}
        </ScrollView>
    )
}
