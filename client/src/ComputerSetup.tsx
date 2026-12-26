import React, { useEffect, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { setupBlock, setupStep, type DesktopSharing, type DesktopState, type SetupStep } from './desktopSharing'
import { Pending } from './Feedback'
import { Inspector } from './ScreenNavigation'
import { feedback, layout, useTheme } from './theme'
import { Button, Problem, SettingSwitch, T, s } from './ui'

export const starting = 'Starting. The first screen session downloads a component, which can take a few minutes on a slow connection.'

const steps: { step: SetupStep; title: string; detail: string }[] = [
    {
        step: 'pair', title: 'Pair this Mac',
        detail: 'Connects this Mac to your space. You choose what to share each time.',
    },
    {
        step: 'accessibility', title: 'Let bots use your apps',
        detail: 'macOS calls this Accessibility. In System Settings, turn on DroverHand. This step then finishes by itself.',
    },
    {
        step: 'recording', title: 'Let bots see your screen',
        detail: 'macOS calls this Screen Recording. In System Settings, turn on DroverHand. If macOS quits and reopens DroverHand, go to Computers to start sharing.',
    },
    {
        step: 'share', title: 'Share the screen',
        detail: 'Bots ask in the chat first. Then they can see everything on this screen, and use apps you allow in the background.',
    },
]

export function Choice({ title, detail, ...props }: {
    title: string
    detail: string
    value: boolean
    disabled?: boolean
    onValueChange: (value: boolean) => void
}) {
    return (
        <View style={s.row}>
            <View style={s.fill}>
                <T>{title}</T>
                <T kind="sub">{detail}</T>
            </View>
            <SettingSwitch accessibilityLabel={title} {...props} />
        </View>
    )
}

/** Leads through what a Mac needs before a bot can use its screen, one step at a time. */
export function ComputerSetup({ desktop, state, pair, asking, problem, close }: {
    desktop: DesktopSharing
    state: DesktopState
    pair: () => void
    asking: boolean
    problem: string
    close: () => void
}) {
    const c = useTheme()
    const [control, setControl] = useState(false)
    const current = setupStep(state)
    const block = setupBlock(state)
    const lost = state.phase === 'closed' || state.phase === 'unavailable'
    const waiting = asking || !['ready', 'unpaired', 'sharing'].includes(state.phase)
    const watching = state.phase === 'ready' || state.phase === 'unpaired'
    const checking = current !== 'pair' && state.setup?.state === 'checking'

    // macOS does not tell an app when a permission changes, so the open setup asks for it.
    useEffect(() => {
        if (!watching) return
        void desktop.check()
        const timer = setInterval(() => void desktop.check(), feedback.recheck)
        return () => clearInterval(timer)
    }, [desktop, watching])

    // Each session starts with nothing chosen.
    useEffect(() => {
        if (current === 'done') setControl(false)
    }, [current])

    const at = steps.findIndex(({ step }) => step === current)
    const position = at < 0 ? steps.length : at

    function action(step: SetupStep) {
        if (step === 'pair') return <Button title="Pair this Mac" primary disabled={waiting} press={pair} style={s.listAction} />
        if (step === 'accessibility') return (
            <Button title="Open Accessibility settings" primary style={s.listAction}
                press={() => void desktop.allow('accessibility')} />
        )
        if (step === 'recording') return (
            <Button title="Open Screen Recording settings" primary style={s.listAction}
                press={() => void desktop.allow('recording')} />
        )
        return (
            <>
                <Choice title="Mouse and keyboard" value={control} disabled={waiting} onValueChange={setControl}
                    detail="Bots can also bring apps you allow to the front and take over the mouse and keyboard." />
                <Button title="Start sharing" primary disabled={waiting} style={s.listAction}
                    press={() => void desktop.start({ folders: [], screen: true, control })} />
            </>
        )
    }

    return (
        <Inspector visible accessibilityLabel="Set up this Mac"
            supportedOrientations={['portrait', 'landscape']} onRequestClose={close}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <View style={s.fill}><T kind="name" one>Set up this Mac</T></View>
                    <Button title="Close setup" label="Close" press={close} />
                </View>
                <ScrollView contentContainerStyle={s.page}>
                    {!!problem && <Problem text={problem} />}
                    {!!state.notice && <View accessibilityLiveRegion="polite"><T>{state.notice}</T></View>}
                    {lost ? (
                        <Button title="Try again" primary press={() => void desktop.open()} style={s.listAction} />
                    ) : (
                        <>
                            <View accessibilityLiveRegion="polite">
                                <T kind="sub">
                                    {current === 'done' ? 'This Mac is ready.' : `Step ${position + 1} of ${steps.length}`}
                                </T>
                            </View>
                            {steps.map(({ step, title, detail }, index) => {
                                const open = step === current
                                const done = index < position
                                return (
                                    <View key={step} style={[s.panel, { backgroundColor: open ? c.panel : c.base }]}>
                                        <View style={[s.row, { flexWrap: 'wrap' }]}>
                                            <View style={s.fill}>
                                                <T kind="name" color={open || done ? c.ink : c.sub}>{title}</T>
                                            </View>
                                            {!open && <T kind="sub" color={done ? c.success ?? c.live : c.sub}>{done ? 'Done' : 'Not yet'}</T>}
                                        </View>
                                        {open && (block && step !== 'pair' ? <T color={c.error}>{block}</T> : (
                                            <>
                                                <T kind="sub">{detail}</T>
                                                {state.phase === 'starting' && (
                                                    <Pending>{starting}</Pending>
                                                )}
                                                {checking ? <Pending>Checking the permissions of this Mac…</Pending> : action(step)}
                                            </>
                                        ))}
                                    </View>
                                )
                            })}
                            {current === 'done' && (
                                <View style={{ gap: layout.inset }}>
                                    <T>A bot can use this screen once its computer tools are turned on in Crew.</T>
                                    <Button title="Done" primary press={close} style={s.listAction} />
                                </View>
                            )}
                        </>
                    )}
                </ScrollView>
            </SafeAreaView>
        </Inspector>
    )
}
