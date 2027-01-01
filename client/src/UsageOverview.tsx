import React from 'react'
import { View } from 'react-native'
import { cacheShare, costLines, tokenWords, type ModelStats, type UsageStats } from './crewUsage'
import { layout, useTheme } from './theme'
import { Button, Icon, T, s } from './ui'

export const views = ['Cost', 'Tokens', 'Limits', 'Bots'] as const
export type UsageView = typeof views[number]
export type UsageLine = { id: string; label: string; connection?: string; stats: UsageStats; model: boolean }

function cacheWords(stats: UsageStats) {
    const share = cacheShare(stats)
    return share ? [share.label, share.hits + ' cached', share.misses + ' uncached'] : ['No input tokens']
}

function Cache({ stats }: { stats: UsageStats }) {
    const c = useTheme()
    const share = cacheShare(stats)
    if (!share) return <T kind="sub">No input tokens</T>
    const [, hits, misses] = cacheWords(stats)
    return (
        <View style={s.group}>
            <T kind="name">{share.label}</T>
            <View style={{ flexDirection: 'row', height: layout.inset, borderRadius: layout.small, overflow: 'hidden', backgroundColor: c.edge }}>
                <View style={{ width: `${share.percent}%`, backgroundColor: c.live }} />
            </View>
            <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between' }]}>
                <T kind="sub" color={c.live}>{hits}</T>
                <T kind="sub">{misses}</T>
            </View>
        </View>
    )
}

function figures(stats: UsageStats, view: UsageView) {
    if (view === 'Cost') return costLines(stats)
    return [
        { label: 'Input tokens', amount: tokenWords(stats.input) },
        { label: 'Output tokens', amount: tokenWords(stats.output) },
    ]
}

function missing(stats: UsageStats) {
    if (!stats.unknown) return undefined
    return stats.unknown === 1 ? '1 call has no price.' : tokenWords(stats.unknown) + ' calls have no price.'
}

function Metrics({ stats, view, summary = false }: { stats: UsageStats; view: UsageView; summary?: boolean }) {
    const c = useTheme()
    const excluded = view === 'Cost' && missing(stats)
    return (
        <View style={[s.columns, { gap: layout.space, alignItems: 'center' }]}>
            <View style={[s.column, { flexBasis: layout.tabletRail }]}>
                <View style={[s.row, { flexWrap: 'wrap', gap: layout.space }]}>
                    {figures(stats, view).map(({ label, amount }) => (
                        <View key={label} style={{ gap: layout.small, maxWidth: '100%' }}>
                            <T kind="sub">{label}</T>
                            <T kind={summary ? 'title' : 'name'}>{amount}</T>
                        </View>
                    ))}
                </View>
                {!!excluded && <T kind="sub" color={c.warning}>{excluded}</T>}
            </View>
            <View style={[s.column, { flexBasis: layout.tabletRail }]}>
                <Cache stats={stats} />
            </View>
        </View>
    )
}

export function Overview({ stats, view, provider, onlyModel }: {
    stats: UsageStats; view: UsageView; provider?: string; onlyModel?: ModelStats
}) {
    const c = useTheme()
    return (
        <View style={{ gap: layout.inset }}>
            <T kind="name">{provider || 'All providers'}</T>
            <View style={[s.panel, { backgroundColor: c.card, gap: layout.inset }]}>
                {onlyModel && (
                    <View style={s.group}>
                        <T kind="mono" one>{onlyModel.model}</T>
                        {!!onlyModel.connection && <T kind="sub" one>{onlyModel.connection}</T>}
                    </View>
                )}
                <Metrics stats={stats} view={view} summary />
                {view === 'Cost' && stats.planCalls > 0 && (
                    <T kind="sub">“Would have cost” shows the estimated API value of calls covered by a plan.</T>
                )}
            </View>
            {!onlyModel && <T kind="name">{provider ? 'Models' : 'Providers'}</T>}
        </View>
    )
}

export function BreakdownRow({ item, view, choose }: {
    item: UsageLine; view: UsageView; choose: (provider: string) => void
}) {
    const c = useTheme()
    const { label, stats, model } = item
    const calls = stats.calls === 1 ? '1 call' : tokenWords(stats.calls) + ' calls'
    const style = [s.panel, { backgroundColor: c.panel, gap: layout.inset, alignItems: 'stretch' as const }]
    const content = (
        <>
            <View style={s.row}>
                <View style={s.fill}><T one kind={model ? 'mono' : 'name'}>{label}</T></View>
                <T kind="sub">{calls}</T>
                {!model && <Icon name="Next" color={c.sub} size={layout.smallIcon} />}
            </View>
            {!!item.connection && <T kind="sub" one>{item.connection}</T>}
            <Metrics stats={stats} view={view} />
        </>
    )
    if (model) return <View style={style}>{content}</View>
    const title = [
        'View models for ' + label, calls,
        ...figures(stats, view).map(({ label, amount }) => label + ' ' + amount),
        view === 'Cost' && missing(stats), ...cacheWords(stats),
    ].filter(Boolean).join(', ')
    return <Button title={title} press={() => choose(label)} style={style}>{content}</Button>
}
