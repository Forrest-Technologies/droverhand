import React, { useLayoutEffect, useRef, useState } from 'react'
import { Text, View, useWindowDimensions } from 'react-native'
import type { Request } from './client'
import { focusControl } from './Feedback'
import { SandboxKeyboard, type KeyboardRef } from './SandboxKeyboard'
import { terminalKey } from './sandboxKeys'
import { leaveChord } from './screenKeys'
import { openTerminal } from './sandboxSessions'
import { TerminalGrid } from './terminalGrid'
import { useSandboxSession } from './useSandboxSession'
import { useTheme } from './theme'
import { Button, T, s } from './ui'

type Props = { request: Request; bot: string; working: boolean; fallback: () => void }

export function SandboxTerminal(props: Props) {
    const [width, measure] = useState(0)
    return (
        <View onLayout={e => measure(e.nativeEvent.layout.width)}>
            {width > 0 && <Terminal {...props} width={width} />}
        </View>
    )
}

function Terminal({ request, bot, fallback, working, width }: Props & { width: number }) {
    const c = useTheme()
    const grid = useRef(new TerminalGrid())
    const [lines, display] = useState(() => grid.current.lines())
    const paint = useRef<number | undefined>(undefined)
    const [error, report] = useState('')
    const stop = useRef<React.ComponentRef<typeof View>>(null)
    const keyboard = useRef<KeyboardRef>(null)
    const { height, fontScale } = useWindowDimensions()
    const rows = Math.max(4, Math.floor(height / (2 * s.mono.lineHeight * fontScale)))
    const columns = Math.max(2, Math.floor(width / (s.mono.fontSize * 0.62 * fontScale)))
    function redraw() {
        if (paint.current !== undefined) return
        paint.current = requestAnimationFrame(() => {
            paint.current = undefined
            display(grid.current.lines())
        })
    }
    const { phase, current, fail, retry } = useSandboxSession(request, bot, openTerminal, chunk => {
        if (grid.current.columns !== columns || grid.current.rows !== rows) grid.current.resize(columns, rows)
        grid.current.write(chunk)
        redraw()
    }, () => {
        if (paint.current !== undefined) cancelAnimationFrame(paint.current)
        paint.current = undefined
        grid.current = new TerminalGrid()
        display([])
        report('')
    })
    useLayoutEffect(() => {
        if (grid.current.columns !== columns || grid.current.rows !== rows) grid.current.resize(columns, rows)
        try { current.current?.resize(columns, rows) } catch { fail() }
        if (phase === 'open') redraw()
    }, [columns, rows, phase])
    function write(text?: string) {
        if (!text) return report('That key isn’t supported. Try another key.')
        report('')
        try { current.current?.write(text) } catch { fail() }
    }
    const colors = [c.sub, c.error, c.success ?? c.live, c.warning ?? c.intent, c.live, c.delegation ?? c.intent, c.live, c.ink]
    const message = {
        connecting: 'Connecting to the terminal…',
        reconnecting: 'The connection dropped. Reconnecting…',
        failed: 'The connection failed. Check the shell before repeating any input.',
        closed: 'This terminal closed.',
        unavailable: 'Interactive terminal unavailable. You can still run individual commands.',
        hidden: 'Disconnected while the app was hidden.',
        open: leaveChord + ' leaves the keyboard. Stop sends Ctrl+C.',
    }[phase]
    return (
        <View style={s.group}>
            <View accessibilityLiveRegion="polite">
                <T color={error || phase === 'failed' ? c.error : c.ink}>{error || message}</T>
            </View>
            {phase === 'open' ? <>
                <View style={s.row}>
                    <View style={s.fill}>
                        <T kind="sub">{working ? 'The bot has an active run. ' : ''}Keep secrets out of commands and output.</T>
                    </View>
                    <Button title="Stop" ref={stop} destructive press={() => write('\x03')} />
                </View>
                <View accessibilityLiveRegion="polite" style={{ backgroundColor: c.panel,
                    height: rows * s.mono.lineHeight * fontScale, overflow: 'hidden' }}>
                    {lines.map((line, y) => <Text selectable numberOfLines={1} key={y} style={s.mono}>
                        {line.length === 0 && ' '}
                        {line.map((run, i) => <Text key={i} style={{
                            color: run.cursor ? c.panel : colors[run.color ?? 7],
                            backgroundColor: run.cursor ? c.ink : undefined,
                            fontWeight: run.bold ? 'bold' : 'normal',
                        }}>{run.cursor && run.text === ' ' ? '\u00a0' : run.text}</Text>)}
                    </Text>)}
                </View>
                <SandboxKeyboard field={keyboard} label="Terminal keyboard" terminal send={key => write(terminalKey(key))}
                    leave={() => focusControl(stop.current)} text={write} />
            </> : phase !== 'connecting' && phase !== 'reconnecting' && <>
                <Button title={phase === 'closed' ? 'Open terminal' : 'Try again'} press={retry} />
                <Button title="Run a single command" press={fallback} />
            </>}
        </View>
    )
}
