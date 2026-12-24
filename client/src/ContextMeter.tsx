import React, { useEffect, useRef, useState } from 'react'
import { StyleSheet, View } from 'react-native'
import { failure, type Request } from './client'
import { contextRows, contextTotal, shortenedAll, shortenedPart, type ContextUse } from './contextUse'
import { Pending } from './Feedback'
import { Floating } from './KnowledgePieces'
import { cardLayout, contextLayout, layout, useTheme } from './theme'
import { Button, Problem, T, s } from './ui'

/** What the last run filled. It is read again after each run, and a conversation nobody can read has no ring. */
export function useContextMeter(request: Request, thread: string, shown: boolean, running: boolean) {
    const [use, read] = useState<ContextUse>()
    const [shortening, wait] = useState(false)
    const [receipt, report] = useState('')
    const [problem, warn] = useState('')
    const pending = useRef(false)
    useEffect(() => {
        if (!shown || running) return
        let live = true
        request<ContextUse>('context', { thread }).then(
            value => { if (live) read(value) },
            // The ring is an extra. Without an answer there is nothing true to draw.
            () => { if (live) read(undefined) },
        )
        return () => { live = false }
    }, [request, thread, shown, running])
    useEffect(() => {
        if (running) report('')
    }, [running])

    async function shorten() {
        if (pending.current) return
        pending.current = true
        wait(true)
        report('')
        warn('')
        try {
            const { more } = await request<{ more: boolean }>('shortenContext', { thread })
            report(more ? shortenedPart : shortenedAll)
        } catch (error) {
            warn(failure(error))
        } finally {
            pending.current = false
            wait(false)
        }
    }
    return { use: shown ? use : undefined, shortening, receipt, problem, shorten }
}

export default function ContextMeter({ meter, main, memory }: {
    meter: ReturnType<typeof useContextMeter>
    /** Only the main conversation with a bot is summarized. */
    main?: boolean
    memory?: { title: string; open: () => void }
}) {
    const { use, shortening, receipt, problem, shorten } = meter
    if (!use?.ring) return null
    const rows = contextRows(use)
    return (
        <Floating title={`Context ${use.ring.percent}% full`} button={<Ring percent={use.ring.percent} />}>
            {close => (
                <View style={{ padding: layout.gap, gap: layout.gap }}>
                    <T kind="name">What fills the context</T>
                    <T>{contextTotal(use)}</T>
                    <View>
                        {rows.map(({ name, tokens, share }) => (
                            <View key={name} accessible accessibilityLabel={`${name}, ${tokens.toLocaleString()} tokens, ${share}`}
                                style={[s.row, { alignItems: 'flex-start', paddingVertical: layout.small }]}>
                                <View style={s.fill}><T>{name}</T></View>
                                <T>{tokens.toLocaleString()}</T>
                                <View style={{ width: contextLayout.share, alignItems: 'flex-end' }}><T kind="sub">{share}</T></View>
                            </View>
                        ))}
                    </View>
                    <T kind="sub">Counted on the last reply.</T>
                    {!!receipt && <View accessibilityLiveRegion="polite"><T>{receipt}</T></View>}
                    {!!problem && <Problem text={problem} />}
                    {main && (shortening
                        ? <Pending>Shortening this conversation. This can take a few minutes.</Pending>
                        : <Button title="Shorten now" press={() => void shorten()} style={{ alignSelf: 'flex-start' }} />)}
                    {memory && <Button title={memory.title} style={{ alignSelf: 'flex-start' }} press={() => {
                        close()
                        memory.open()
                    }} />}
                </View>
            )}
        </Floating>
    )
}

/** Two half circles, each behind a window onto its own side, turned to where the share ends. */
function Ring({ percent }: { percent: number }) {
    const c = useTheme()
    const { ring } = contextLayout
    const circle = { width: ring, height: ring, borderRadius: ring / 2, borderWidth: cardLayout.focus }
    const angle = Math.min(100, percent) * 3.6
    const half = (side: 'left' | 'right', end: number) => (
        <View style={{ position: 'absolute', [side]: 0, width: ring / 2, height: ring, overflow: 'hidden' }}>
            <View style={[circle, { position: 'absolute', [side]: 0, borderColor: 'transparent', borderTopColor: c.sub,
                borderRightColor: c.sub, transform: [{ rotate: end - 135 + 'deg' }] }]} />
        </View>
    )
    return (
        <View style={{ width: ring, height: ring }}>
            <View style={[circle, StyleSheet.absoluteFill, { borderColor: c.edge }]} />
            {half('right', Math.min(angle, 180))}
            {angle > 180 && half('left', angle)}
        </View>
    )
}
