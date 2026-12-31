import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { Pending } from './Feedback'
import { type Request, failure } from './client'
import { limitWords, type ProviderLimits, type QuotaWindow } from './crewUsage'
import { feedback, layout, useTheme } from './theme'
import { Problem, T, s } from './ui'

function Window({ window, now, personal, showTime }: { window: QuotaWindow; now: number; personal: boolean; showTime: boolean }) {
    const c = useTheme()
    const { left, reset, amount, checked } = limitWords(window, now, personal)
    return (
        <View style={s.group}>
            <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between' }]}>
                <T kind="name">{window.label}</T>
                {!!left && <T kind="name">{left}</T>}
            </View>
            {!!left && (
                <View style={{ height: layout.inset, borderRadius: layout.small, overflow: 'hidden', backgroundColor: c.edge }}>
                    <View style={{ height: '100%', width: `${window.percent ?? 0}%`, backgroundColor: c.live }} />
                </View>
            )}
            <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between' }]}>
                {!!amount && <T kind="sub">{amount}</T>}
                <T kind="sub">{reset}</T>
            </View>
            {showTime && <T kind="sub">{checked}</T>}
        </View>
    )
}

export function UsageLimits({ request }: { request: Request }) {
    const c = useTheme()
    const [entries, setEntries] = useState<ProviderLimits[]>()
    const [error, fail] = useState('')
    const [now, tick] = useState(Date.now)
    useEffect(() => {
        let current = true
        request<ProviderLimits[]>('providerLimits').then(data => {
            if (current) {
                tick(Date.now())
                setEntries(data)
            }
        }).catch(e => { if (current) fail(failure(e)) })
        return () => { current = false }
    }, [request])
    useEffect(() => {
        if (!entries?.some(entry => entry.windows.length)) return
        const timer = setInterval(() => tick(Date.now()), feedback.recheck)
        return () => clearInterval(timer)
    }, [entries])
    if (error) return <Problem text={error} />
    if (!entries) return <Pending>Loading limits…</Pending>
    if (!entries.length) return <T>No supported connections are available to you.</T>
    return (
        <View style={{ gap: layout.space }}>
            {entries.map(item => {
                const first = item.windows[0]
                const together = first && item.windows.every(w => w.checkedAt === first.checkedAt)
                return (
                    <View key={item.id} style={[s.panel, { backgroundColor: c.panel, gap: layout.space }]}>
                        <View style={{ gap: layout.small }}>
                            <T kind="name">{item.provider}</T>
                            {item.connection !== item.provider && <T kind="sub" one>{item.connection}</T>}
                            {!!item.model && <T kind="mono" one>{item.model}</T>}
                            <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between' }]}>
                                <T kind="sub">{item.personal ? 'Your plan' : 'Shared API capacity'}</T>
                                {together && <T kind="sub">{limitWords(first, now, item.personal).checked}</T>}
                            </View>
                        </View>
                        {item.refresh === 'runs' && <T kind="sub">Updates during bot runs.</T>}
                        {item.refresh === 'partial' && <T kind="sub">Session and weekly limits update during bot runs.</T>}
                        {item.refresh === 'unavailable' && (
                            <T kind="sub">{first ? 'Refresh unavailable. Showing the last reading.' : 'Refresh unavailable. Try again later.'}</T>
                        )}
                        {item.windows.map(window => (
                            <Window key={window.label} window={window} now={now} personal={item.personal} showTime={!together} />
                        ))}
                        {!item.windows.length && item.refresh !== 'unavailable' && <T kind="sub">No limits reported.</T>}
                    </View>
                )
            })}
        </View>
    )
}
