import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { StyleSheet, View } from 'react-native'
import { failure, type Request } from './client'
import type { ConnectorPairing } from './connectors'
import { Choice, ComputerSetup, starting } from './ComputerSetup'
import { canSetUp, canShareScreen, desktopActivity, desktopPlace, needsSetup, setupBlock, type DesktopSharing } from './desktopSharing'
import { Pending } from './Feedback'
import { Button, Problem, T, s } from './ui'
import { feedback, layout, useTheme } from './theme'

const styles = StyleSheet.create({
    card: { padding: layout.space, gap: layout.inset, borderRadius: layout.card },
    wrap: { flexWrap: 'wrap' },
    bar: { paddingHorizontal: layout.inset, paddingVertical: layout.small, gap: layout.gap, flexWrap: 'wrap', borderBottomWidth: StyleSheet.hairlineWidth },
    words: { flexGrow: 1, flexShrink: 1, flexBasis: layout.menu },
})

const waiting = {
    loading: 'Checking this computer…',
    pairing: 'Pairing this computer…',
    starting,
    stopping: 'Stopping…',
    removing: 'Removing the pairing…',
} as const

const useDesktop = (desktop: DesktopSharing) => useSyncExternalStore(desktop.subscribe, desktop.get)

/** Pairs this computer and chooses what one session shares. */
export function ThisComputer({ desktop, request, origin, listed, changed }: {
    desktop: DesktopSharing
    request: Request
    origin: string
    /** Ids of the computers in the open space, when known. */
    listed?: string[]
    /** The list of computers may be out of date. */
    changed: () => void
}) {
    const c = useTheme()
    const state = useDesktop(desktop)
    const [folders, setFolders] = useState<string[]>([])
    const [screen, setScreen] = useState(false)
    const [control, setControl] = useState(false)
    const [confirming, setConfirming] = useState<'folders' | 'removal'>()
    const [problem, setProblem] = useState('')
    const [asking, setAsking] = useState(false)
    const [setting, setSetting] = useState(false)
    const { phase, person, block } = state
    const blocked = !!block
    const canShare = canShareScreen(state)
    const mac = !!state.setup
    const missing = needsSetup(state)
    const resumable = missing && canSetUp(state)

    useEffect(() => {
        void desktop.open()
    }, [desktop])

    // What the screen needs can change outside this app at any time, so each resting state reads it
    // again. No system tells when the cause is gone, so it is asked for while a reason shows.
    useEffect(() => {
        if (phase !== 'ready' && phase !== 'unpaired') return
        void desktop.check()
        if (!blocked) return
        const timer = setInterval(() => void desktop.check(), feedback.recheck)
        return () => clearInterval(timer)
    }, [desktop, blocked, phase])

    const last = useRef(phase)
    useEffect(() => {
        const before = last.current
        last.current = phase
        if (before === phase) return
        if (phase === 'sharing' || (before !== 'loading' && (phase === 'ready' || phase === 'unpaired'))) changed()
        // Each session starts with nothing chosen.
        if (before === 'sharing' || before === 'stopping') {
            setFolders([])
            setScreen(false)
            setControl(false)
        }
    }, [phase, changed])

    async function attempt(action: () => Promise<void>) {
        if (asking) return
        setAsking(true)
        setProblem('')
        try {
            await action()
        } catch (error) {
            setProblem(failure(error))
        } finally {
            setAsking(false)
        }
    }

    const pair = () => attempt(async () => {
        const { code } = await request<ConnectorPairing>('createConnectorPairing')
        await desktop.pair(origin, code)
    })
    const addFolder = () => attempt(async () => {
        const path = await desktop.pickFolder()
        if (path) setFolders((chosen) => chosen.includes(path) ? chosen : [...chosen, path])
    })
    function start() {
        setConfirming(undefined)
        void desktop.start({ folders, screen: screen && canShare, control })
    }

    const fix = block?.fix && (
        <Button title="Turn on accessibility" press={() => void desktop.allow(block.fix!)} style={{ alignSelf: 'flex-start' }} />
    )
    const elsewhere = !!person && !!listed && !listed.includes(person.computer)
    let body: React.ReactNode
    if (phase === 'closed' || phase === 'unavailable') {
        body = (
            <Button title="Try again" style={{ alignSelf: 'flex-start' }}
                press={() => void desktop.open()} />
        )
    } else if (phase === 'unpaired') {
        body = (
            <>
                <T>Bots can work in folders or on the screen of this computer while DroverHand is open. You choose what to share each time.</T>
                {mac ? <Button title="Set up this Mac" primary press={() => setSetting(true)} style={s.listAction} /> : (
                    <Button title="Pair this computer" primary disabled={asking} press={() => void pair()} style={s.listAction} />
                )}
                {block && <T kind="sub">{block.reason}</T>}
                {fix}
            </>
        )
    } else if (phase === 'sharing') {
        body = (
            <View style={{ gap: layout.small }}>
                {!!state.screen && <T>{state.screen.control ? 'Sharing the screen, mouse and keyboard.' : 'Sharing the screen. Bots can use apps you allow in the background.'}</T>}
                {!!state.folders.length && <T>Sharing files and commands in:</T>}
                {state.folders.map((path) => <T key={path} kind="mono" one select>{path}</T>)}
            </View>
        )
    } else if (phase !== 'ready') {
        body = (
            <View style={[s.row, styles.wrap]} accessibilityLiveRegion="polite">
                <Pending>{waiting[phase]}</Pending>
                {phase === 'starting' && <Button title="Stop" press={() => void desktop.stop()} />}
            </View>
        )
    } else if (confirming) {
        body = (
            <>
                <T>
                    {confirming === 'folders'
                        ? 'Bots that can use this computer will read and change files in these folders and run commands as you. Commands can reach everything you can on this computer, including your DroverHand sign-in.'
                        : 'Remove this pairing? Bots lose access to this computer until you pair it again.'}
                </T>
                {confirming === 'folders' && folders.map((path) => <T key={path} kind="mono" one select>{path}</T>)}
                <View style={[s.row, styles.wrap]}>
                    <Button title="Cancel" press={() => setConfirming(undefined)} />
                    {confirming === 'folders' ? <Button title="Share these folders" primary press={start} /> : (
                        <Button title="Remove pairing" primary destructive mark="Trash" press={() => {
                            setConfirming(undefined)
                            void desktop.unpair()
                        }} />
                    )}
                </View>
            </>
        )
    } else {
        body = (
            <>
                {missing ? (
                    <View style={{ gap: layout.small }}>
                        <T>Screen</T>
                        <T kind="sub">{setupBlock(state) || 'Bots can use this screen after you allow it in macOS.'}</T>
                        {resumable && <Button title="Finish screen setup" primary={!folders.length} press={() => setSetting(true)} style={s.listAction} />}
                    </View>
                ) : (
                    <>
                        <Choice title="Screen" detail={block?.reason ?? 'Bots ask in the chat first. Then they can see everything on this screen, and use apps you allow in the background. Apps they open stay open after you stop.'}
                            value={screen && !blocked} disabled={blocked}
                            onValueChange={(value) => {
                                setScreen(value)
                                if (!value) setControl(false)
                            }} />
                        {fix}
                        <Choice title="Mouse and keyboard" detail="Bots can also bring apps you allow to the front and take over the mouse and keyboard."
                            value={control && !blocked} disabled={!screen || blocked} onValueChange={setControl} />
                    </>
                )}
                <View style={{ gap: layout.small }}>
                    <T>Folders</T>
                    <T kind="sub">Bots can change files and run commands.</T>
                    {folders.map((path) => (
                        <View key={path} style={s.row}>
                            <View style={s.fill}><T kind="mono" one select>{path}</T></View>
                            <Button title={`Do not share ${path}`} icon="×"
                                press={() => setFolders((chosen) => chosen.filter((other) => other !== path))} />
                        </View>
                    ))}
                    <Button title="Add a folder" disabled={asking} press={() => void addFolder()} style={{ alignSelf: 'flex-start' }} />
                </View>
                <View style={[s.row, styles.wrap]}>
                    <Button title="Start sharing" primary={!resumable || !!folders.length} disabled={!(screen && canShare) && !folders.length}
                        press={() => folders.length ? setConfirming('folders') : start()} />
                    {elsewhere && <Button title="Remove pairing" destructive press={() => setConfirming('removal')} />}
                </View>
            </>
        )
    }

    return (
        <View style={[styles.card, { backgroundColor: c.panel }]}>
            <View>
                <T kind="name">This computer</T>
                {!!person && <T kind="sub" lines={2}>{desktopPlace(person, origin)}</T>}
            </View>
            {!!problem && !setting && <Problem text={problem} />}
            {!!state.notice && <View accessibilityLiveRegion="polite"><T>{state.notice}</T></View>}
            {body}
            {setting && (
                <ComputerSetup desktop={desktop} state={state} pair={() => void pair()} asking={asking}
                    problem={problem} close={() => setSetting(false)} />
            )}
        </View>
    )
}

/** The running session on every screen: what a bot is doing, its questions, pause and stop. */
export function SharingBar({ desktop }: { desktop: DesktopSharing }) {
    const c = useTheme()
    const state = useDesktop(desktop)
    if (state.phase !== 'sharing' && state.phase !== 'stopping') return null
    const { screen } = state
    const question = screen?.asking
    return (
        <View style={[s.row, styles.bar, { backgroundColor: c.panel, borderColor: c.line }]}>
            <View style={styles.words} accessibilityLiveRegion={question ? 'assertive' : 'polite'}>
                <T color={screen?.problem ? c.error : c.ink}>
                    {question ? `Allow ${question.bot} to use ${question.app}?` : desktopActivity(state)}
                </T>
            </View>
            {question ? (
                <>
                    <Button title="Deny" press={() => void desktop.answer(question.id, 'deny')} />
                    <Button title="Allow in this chat" press={() => void desktop.answer(question.id, 'once')} />
                    {question.canRemember && (
                        <Button title="Allow in every chat" press={() => void desktop.answer(question.id, 'session')} />
                    )}
                </>
            ) : screen && !screen.problem && state.phase === 'sharing' && (
                <Button title={screen.paused ? 'Resume screen' : 'Pause screen'} press={() => void desktop.pause(!screen.paused)} />
            )}
            <Button title="Stop sharing" destructive disabled={state.phase === 'stopping'} press={() => void desktop.stop()} />
        </View>
    )
}
