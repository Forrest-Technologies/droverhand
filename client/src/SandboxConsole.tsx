import React, { useEffect, useRef, useState } from 'react'
import { AppState, Image, ScrollView, View } from 'react-native'
import type { Bot, Request } from './client'
import type { SandboxStatus } from './botSandbox'
import { useBackAction } from './bridge'
import { CrewDialog } from './CrewActions'
import { useOptions } from './EditorChoices'
import { GitAccessRows } from './GitAccounts'
import type { BotGitAccess } from './gitConnections'
import { LiveSandboxScreen } from './LiveSandboxScreen'
import { SandboxTerminal } from './SandboxTerminal'
import { ScreenTarget } from './ScreenTarget'
import { ScreenControls } from './ScreenRequest'
import type { ScreenFrame, ScreenInput } from './screenAccess'
import { useServiceAction } from './ServiceScreen'
import { SandboxSecrets } from './SandboxSecrets'
import {
    commandProblem, powerChoices, powerLabels, type CommandResult, type Power, type SecretName,
} from './sandboxManagementHandlers'
import { useTheme } from './theme'
import { Button, Face, Input, T, s } from './ui'
import { useWheelHeld } from './wheel'

type Props = {
    bot: Bot
    bots: Bot[]
    manage: boolean
    request: Request
    back: () => void
    backTitle: string
    edit: () => void
    git: () => void
}

function stateLine(status: SandboxStatus) {
    if (!status.available) return 'Ask the server operator to connect a sandbox provider.'
    if (!status.hasSandbox) return 'Choose a sandbox policy in settings to run commands.'
    if (status.startFailed) return 'The sandbox failed to start. Check settings before starting again.'
    switch (status.state) {
        case 'running': return 'Running'
        case 'paused': return status.pausedByPersonAt ? 'Paused by a person' : 'Paused'
        case 'none': return 'No machine yet. Run a command to start one.'
        case 'starting': return 'Starting. Refresh to check progress.'
        case 'replacing': return 'Replacing the sandbox. Refresh to check progress.'
        default: return 'Unknown state. Refresh to check again.'
    }
}

function warning(power: Power, status: SandboxStatus) {
    switch (power) {
        case 'pause': return status.pauseKeepsProcesses
            ? 'Work stops until the sandbox resumes. Files and processes are kept.'
            : 'Files are kept, but running processes will stop and unsaved work will be lost.'
        case 'resume': return 'The sandbox will start running again. Usage may incur charges.'
        case 'restart': return 'Restarting interrupts running processes. Save any work first.'
        case 'rebuild': return 'This deletes the sandbox, its files and running processes before creating a new one. Files are lost even if creation fails.'
        case 'turn-off': return 'This deletes the sandbox, its files and running processes. The next use creates an empty sandbox.'
    }
}

export default function SandboxConsole(props: Props) {
    const { request, bot, manage, edit, back } = props
    const c = useTheme()
    const [status, update] = useState<SandboxStatus>()
    const [power, confirm] = useState<Power>()
    const [screen, view] = useState<'live' | 'snapshot' | 'terminal'>()
    const [command, write] = useState('')
    const [result, show] = useState<CommandResult>()
    const [access, inspect] = useState(!manage)
    const { busy, feedback, run, active } = useServiceAction()
    const args = { bot: bot.id }
    function refresh() {
        if (!manage || busy) return
        update(undefined)
        void run('Checking sandbox…', () => request<SandboxStatus>('sandboxStatus', args), update,
            'Couldn’t check this sandbox. Check your access and refresh.')
    }
    useEffect(refresh, [request, bot.id, manage])
    function change(power: Power) {
        confirm(undefined)
        update(undefined)
        show(undefined)
        void run('Updating sandbox…', () => request<SandboxStatus>('sandboxPower', { ...args, power }), update,
            'Couldn’t confirm the change. Refresh before trying again.')
    }
    function execute() {
        if (busy || commandProblem(command)) return
        write('')
        show(undefined)
        void run('Running command…', async () => {
            const output = await request<CommandResult>('sandboxCommand', { ...args, command })
            if (active.current) show(output)
            return request<SandboxStatus>('sandboxStatus', args)
        }, update, 'The command may have run. Refresh and check the result before trying again.')
        update(undefined)
    }
    const powers = status && powerChoices(status)
    const usable = !!powers?.length
    const title = screen === 'terminal' ? 'Sandbox terminal' : screen ? 'Sandbox screen' : 'Sandbox'
    function close() {
        if (!screen) return back()
        view(undefined)
        refresh()
    }
    useBackAction(!power, close)
    const held = useWheelHeld()
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button title={screen ? 'Back to console' : props.backTitle} icon="‹" press={close} />
                <Face bot={bot} />
                <View style={s.fill}>
                    <T kind="chatName">{title}</T>
                    <T kind="sub" one>{bot.name}</T>
                </View>
                {manage && !screen && <Button title="Refresh sandbox" icon="↻" disabled={busy} press={refresh} />}
            </View>
            <ScrollView key={title} contentContainerStyle={[s.page, !!screen && s.workspace]} keyboardShouldPersistTaps="handled"
                automaticallyAdjustKeyboardInsets scrollEnabled={!held}>
                {screen === 'terminal' ? <SandboxTerminal request={request} bot={bot.id} working={!!status?.botWorking} fallback={close} />
                    : screen === 'live' ? <LiveSandboxScreen request={request} bot={bot.id} name={bot.name}
                        working={!!status?.botWorking} fallback={() => view('snapshot')} />
                    : screen === 'snapshot' ? <Desktop request={request} bot={bot.id} /> : <>
                    {!manage && <T>Only space owners and admins can run commands, use the screen or change access.</T>}
                    {feedback}
                    {status && <View style={[s.panel, { backgroundColor: c.panel }]}>
                        <View style={s.row}>
                            <View style={s.fill} accessibilityLiveRegion="polite">
                                <T kind="name" color={status.startFailed ? c.error : c.ink}>{stateLine(status)}</T>
                                {status.botWorking && <T>The bot has an active run.</T>}
                                {status.lastUsedAt && <T kind="sub">Last used {new Date(status.lastUsedAt).toLocaleString()}</T>}
                            </View>
                            <Button title="Sandbox settings" press={edit}><T color={c.intent} kind="name">Settings</T></Button>
                        </View>
                        {usable && <View style={[s.row, { flexWrap: 'wrap' }]}>
                            {status.state === 'running' && status.terminal === true &&
                                <Button title="Open terminal" press={() => view('terminal')} />}
                            {status.desktop && status.desktopOffered && status.state === 'running' &&
                                <Button title="View screen" press={() => view(status.screenStream === false ? 'snapshot' : 'live')} />}
                            {powers.map(item =>
                                <Button key={item} title={powerLabels[item]} press={() => confirm(item)}>
                                    <T kind="name" color={item === 'turn-off' || item === 'rebuild' ? c.error : c.ink}>
                                        {powerLabels[item]}
                                    </T>
                                </Button>)}
                        </View>}
                    </View>}
                    {usable && status && <>
                        <T kind="chatName">Command</T>
                        <T kind="sub">{status.terminal === false && 'Interactive terminal unavailable. '}
                            {status.state === 'paused' && 'Running a command resumes this sandbox. '}
                            Each command runs in a new shell. Keep secrets out of commands and output.</T>
                        <Input label="Shell command" multiline autoCorrect={false} autoCapitalize="none" spellCheck={false}
                            value={command} onChangeText={write} style={[s.mono, { minHeight: s.input.minHeight * 2 }]} />
                        {!!command && !!commandProblem(command) && <T color={c.error}>{commandProblem(command)}</T>}
                        <Button title={status.state === 'paused' ? 'Resume and run command' : 'Run command'}
                            primary disabled={!!commandProblem(command)} press={execute} />
                    </>}
                    {result && <Output result={result} clear={() => show(undefined)} />}
                    {manage && <Button title="Git and secrets" active={access}
                        press={() => inspect(!access)} />}
                    {access && <Access {...props} />}
                    {power && status && <CrewDialog title={powerLabels[power] + ' sandbox?'} close={() => confirm(undefined)}>
                        <T kind="name">{bot.name}</T>
                        <T>{warning(power, status)}</T>
                        <T>This affects everyone using the sandbox.{status.botWorking && ' The bot has an active run.'}</T>
                        <Button title={'Confirm ' + powerLabels[power].toLowerCase()} primary press={() => change(power)} />
                    </CrewDialog>}
                </>}
            </ScrollView>
        </View>
    )
}

function Output({ result, clear }: { result: CommandResult; clear: () => void }) {
    const c = useTheme()
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]} accessibilityLiveRegion="polite">
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name" color={result.exitStatus === 0 && !result.timedOut ? c.ink : c.error}>
                        {result.timedOut ? 'Command timed out' : result.exitStatus == null ? 'No exit status' : 'Exit code ' + result.exitStatus}
                    </T>
                </View>
                <Button title="Clear output" press={clear} />
            </View>
            {result.newSandbox && <T>A new sandbox was created.</T>}
            {!!result.stdout && <T kind="mono" select>{result.stdout}</T>}
            {!!result.stderr && <><T kind="name">Standard error</T><T kind="mono" select>{result.stderr}</T></>}
            {!result.stdout && !result.stderr && <T kind="sub">No output</T>}
            {result.truncated && <T>The server cut this output short.</T>}
        </View>
    )
}

function Access({ request, bot, bots, manage, git }: Props) {
    const names = useOptions<SecretName[]>(request, 'botSecretNames', { bot: bot.id })
    const access = useOptions<BotGitAccess[]>(request, 'botGitAccess', { bot: bot.id })
    const [open, show] = useState(false)
    return (
        <>
            <T kind="chatName">Git access in your runs</T>
            <GitAccessRows access={access} />
            {manage && <Button title="Manage Git accounts" press={git} />}
            <T kind="chatName">Secrets for this bot</T>
            {names.notice}
            {names.data?.length === 0 && <T>No sandbox secrets are assigned.</T>}
            {names.data?.map((item, index) => <View key={index} style={s.group}>
                <T kind="mono" select>{item.name}</T>
                {!!item.description && <T>{item.description}</T>}
                <T kind="sub">{item.from === 'project' ? 'Project — ' + item.projectName : item.from === 'bot' ? 'Bot' : 'Space'}</T>
                <T>{item.mode === 'raw' ? 'Raw value in sandbox' : 'Brokered for ' + item.hosts.join(', ')}</T>
            </View>)}
            {manage && <Button title="Manage space secrets" press={() => show(true)} />}
            {manage && open && <SandboxSecrets {...{ request, bots, bot }} close={() => {
                show(false)
                names.refresh()
            }} />}
        </>
    )
}

function Desktop({ request, bot }: { request: Request; bot: string }) {
    const [frame, show] = useState<ScreenFrame>()
    const [control, enable] = useState(false)
    const generation = useRef(0)
    const { busy, feedback, run, report } = useServiceAction()
    function clear() {
        generation.current++
        show(undefined)
        enable(false)
    }
    function refresh(action?: ScreenInput) {
        if (busy || (action && (!frame || !control))) return
        const current = generation.current
        show(undefined)
        enable(false)
        void run(action ? 'Sending input…' : 'Getting the screen…', async () => {
            if (action) await request('screenInput', { bot, view: frame?.view, ...action })
            if (current === generation.current) return request<ScreenFrame>('screenFrame', { bot, wake: false })
        }, next => {
            if (current === generation.current) {
                show(next)
                enable(control && !!next)
            }
        }, action ? 'Input may have arrived. Refresh the screen before sending anything else.'
            : 'Couldn’t get the screen. Check whether the sandbox is running, then refresh.')
    }
    useEffect(() => {
        refresh()
        const listener = AppState.addEventListener('change', state => {
            if (state !== 'active') clear()
        })
        return () => {
            generation.current++
            listener.remove()
        }
    }, [])
    function failed() {
        clear()
        report('Couldn’t display the picture. Refresh the screen.')
    }
    return (
        <>
            <T>Live screen unavailable. Refresh for a new snapshot.</T>
            <T>{control && frame ? 'Snapshot input enabled without exclusive control' : 'View only'}. Other people and bots can use this screen and see what you enter.</T>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <Button title="Refresh screen" disabled={busy} press={() => refresh()} />
                {frame && <Button title={control ? 'Stop input' : 'Enable input'} press={() => enable(!control)} />}
            </View>
            {feedback}
            {frame && (control ? <>
                <ScreenTarget picture={frame} failed={failed}>
                    {point => <ScreenControls point={point} input={refresh} />}
                </ScreenTarget>
                <Button title="Open terminal" press={() => refresh({ kind: 'open_terminal' })} />
            </> : <Image accessible accessibilityLabel="Sandbox screen snapshot" source={{ uri: frame.screenshot }}
                style={{ width: '100%', aspectRatio: frame.width / frame.height }} onError={failed} />)}
        </>
    )
}
