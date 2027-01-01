import { UsageLimits } from './UsageLimits'
import { Pending } from './Feedback'
import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useState, useEffect } from 'react'
import { FlatList, SafeAreaView, View } from 'react-native'
import { type Bot, type Thread, type Request, failure } from './client'
import { Button, Face, Row, T, s, Problem, Icon } from './ui'
import { layout, useTheme } from './theme'
import { BreakdownRow, Overview, views, type UsageLine, type UsageView } from './UsageOverview'
import type { CrewUsageView as Data, UsageAmount as Amount, UsageTotal as Total, UsageRun as Run, UsagePeriod as Period } from './crewUsage'

type Props = { request: Request; manage: boolean; bots: Bot[]; show: (thread: Thread) => void }
function zoneName() {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
    } catch {
        return 'UTC'
    }
}

function describe(amount: Amount) {
    return [amount.cost, amount.input + ' tokens in', amount.output + ' out', amount.excluded]
        .filter(Boolean)
        .join(', ')
}

function Figure({ amount, title }: { amount: Amount; title?: string }) {
    const c = useTheme()
    return (
        <View style={{ gap: layout.small }}>
            {!!title && <T kind="sub">{title}</T>}
            <T kind="name">{amount.cost}</T>
            <T kind="sub">
                {amount.input} tokens in, {amount.output} out
            </T>
            {!!amount.excluded && (
                <T kind="sub" color={c.ink}>
                    {amount.excluded}
                </T>
            )}
        </View>
    )
}

export default function Usage(props: Props) {
    const { panel, choose: selectPanel } = useSettings()
    const scope = props.manage ? 'Everyone in this space' : 'Your runs in this space'
    return (
        <>
            <Row title="Usage" detail={scope} press={() => selectPanel('usage')} />
            {panel === 'usage' && <Report {...props} scope={scope} close={() => selectPanel()} />}
        </>
    )
}

function Report({ request, bots, scope, close, show }: Props & { scope: string; close: () => void }) {
    const c = useTheme()
    const [zone] = useState(zoneName)
    const [period, pick] = useState('7d')
    const [periods, setPeriods] = useState<Period[]>([])
    const [view, changeView] = useState<UsageView>('Cost')
    const [provider, choose] = useState<string>()
    const [selected, select] = useState<Total>()
    const [result, update] = useState<Data>()
    const [error, fail] = useState('')
    const [refresh, reload] = useState(0)
    const [opening, setOpening] = useState(false)
    const breakdown = !selected && result?.breakdown
    const limits = view === 'Limits'
    const [limitRefresh, reloadLimits] = useState(0)
    const dashboard = breakdown && !limits && view !== 'Bots' ? breakdown : undefined
    const single = dashboard?.providers.length === 1
    const group = single ? dashboard.providers[0] : dashboard?.providers.find(p => p.name === provider)
    const onlyModel = group?.models.size === 1 ? [...group.models.values()][0] : undefined
    const overview = group?.stats ?? dashboard?.total
    const rows: (Total | Run | UsageLine)[] = dashboard
        ? group
            ? onlyModel ? [] : [...group.models].map(([id, entry]) => ({
                id, label: entry.model, connection: entry.connection, stats: entry.stats, model: true,
            }))
            : dashboard.providers.map(({ name, stats }) => ({ id: name, label: name, stats, model: false }))
        : result?.rows ?? []
    const back = () => {
        if (selected) select(undefined)
        else if (group && !single) choose(undefined)
        else close()
    }
    useEffect(() => {
        let current = true
        update(undefined)
        fail('')
        request<Data>('crewUsage', { period, zone, bot: selected?.id })
            .then((data) => {
                if (!current) return
                if (data.periods) setPeriods(data.periods)
                update(data)
            })
            .catch((e) => {
                if (current) fail(failure(e))
            })
        return () => {
            current = false
        }
    }, [request, period, zone, selected, refresh])
    async function jump(item: Run) {
        if (opening) return
        setOpening(true)
        fail('')
        try {
            const thread = await request<Thread>('thread', { thread: item.threadId })
            close()
            show(thread)
        } catch (e) {
            setOpening(false)
            fail(failure(e))
        }
    }
    return (
        <ScreenModal
            onRequestClose={() => {
                if (!opening) back()
            }}
            supportedOrientations={['portrait', 'landscape']}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.fill, { width: '100%', maxWidth: c.settings?.page.maxWidth ?? 790, alignSelf: 'center' }]}>
                    <View style={[s.bar, { borderColor: c.line }]}>
                        <Button
                            icon="‹"
                            title={selected ? 'Back to usage' : group && !single ? 'Show all providers' : 'Back to settings'}
                            press={back}
                            disabled={opening}
                        />
                        <View style={s.fill}>
                            <T kind="name" one>
                                {selected?.name || 'Usage'}
                            </T>
                            <T kind="sub" one>
                                {limits ? 'Provider limits' : scope}
                            </T>
                        </View>
                        <Button
                            title="Refresh usage"
                            icon="↻"
                            press={() => limits ? reloadLimits(v => v + 1) : reload(v => v + 1)}
                            disabled={opening || (!result && !error)}
                        />
                    </View>
                    <FlatList
                        key={selected?.id || group?.name || view}
                        data={limits ? [] : rows}
                        keyExtractor={(row) => row.id}
                        contentContainerStyle={[s.inset, c.settings?.inset]}
                        ListHeaderComponent={
                            <View style={s.group}>
                                {!!breakdown && (
                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                        <T kind="sub">View</T>
                                        {views.map(name => (
                                            <Button key={name} title={name} active={view === name}
                                                press={() => { changeView(name); if (name === 'Bots' || name === 'Limits') choose(undefined) }} />
                                        ))}
                                    </View>
                                )}
                                {limits ? <UsageLimits request={request} key={limitRefresh} /> : (
                                    <>
                                        <T kind="sub">Period in {zone}</T>
                                        <View style={[s.row, { flexWrap: 'wrap', gap: layout.small }]}>
                                            {periods.map((v) => (
                                                <Button
                                                    key={v.id}
                                                    title={v.name}
                                                    press={() => { pick(v.id); choose(undefined) }}
                                                    active={v.id === period}
                                                    disabled={opening}
                                                    style={{ paddingHorizontal: layout.gap }}
                                                />
                                            ))}
                                        </View>
                                        {!!overview?.calls && (
                                            <Overview stats={overview} view={view} provider={group?.name} onlyModel={onlyModel} />
                                        )}
                                        {!dashboard && !!(result?.rows.length || result?.memory) && (
                                            <T kind="sub">Costs are estimates based on model prices.</T>
                                        )}
                                        {!!selected && <T kind="name">Most expensive runs</T>}
                                        {!!error && <Problem text={error} />}
                                        {!!result?.unopened && <T>{result.unopened}</T>}
                                    </>
                                )}
                            </View>
                        }
                        ListFooterComponent={!limits && !dashboard && result?.memory && !selected ? (
                            <View style={[s.panel, { backgroundColor: c.panel }]}>
                                <T kind="name">Memory</T>
                                <T kind="sub">Used by memory through this space’s connections. It isn’t counted for any bot.</T>
                                <Figure amount={result.memory} />
                            </View>
                        ) : undefined}
                        ListEmptyComponent={
                            limits || error || onlyModel || (result?.memory && !selected) ? undefined : !result ? (
                                <Pending>Loading usage…</Pending>
                            ) : selected ? (
                                <T>No runs you can open for this bot in this period.</T>
                            ) : (
                                <T>No model calls in this period.</T>
                            )
                        }
                        renderItem={({ item }) => {
                            if ('stats' in item) return <BreakdownRow item={item} view={view} choose={choose} />
                            if ('name' in item && item.isYours) return (
                                <View style={s.panel}>
                                    <T kind="name">{item.name}</T>
                                    <Figure amount={item.own} />
                                </View>
                            )
                            const bot = 'name' in item ? bots.find((b) => b.id === item.id) : undefined
                            const title =
                                'name' in item
                                    ? item.name + (item.isRemoved ? ', removed' : '')
                                    : item.place
                            const when = 'at' in item ? new Date(item.at).toLocaleString() : undefined
                            const team = 'team' in item ? item.team : undefined
                            const label = [
                                'name' in item ? 'View runs for ' + title : 'Open ' + title,
                                when,
                                team ? 'On its own' : undefined,
                                describe(item.own),
                                team ? 'Including reports, ' + describe(team) : undefined,
                            ]
                                .filter(Boolean)
                                .join(', ')
                            return (
                                <Button
                                    title={label}
                                    disabled={opening}
                                    press={() => ('name' in item ? select(item) : jump(item))}
                                    style={[
                                        s.panel,
                                        {
                                            marginLeft:
                                                'depth' in item ? Math.min(item.depth, 3) * 12 : 0,
                                            backgroundColor: c.panel,
                                            alignItems: 'stretch',
                                            gap: 10,
                                        },
                                    ]}
                                >
                                    <View style={s.row}>
                                        {bot && <Face bot={bot} size={50} />}
                                        <View style={s.fill}>
                                            <T kind="name">{title}</T>
                                            {'model' in item ? (
                                                <T one kind="mono" color={c.sub}>
                                                    {item.model}
                                                </T>
                                            ) : (
                                                <T kind="sub">{when}</T>
                                            )}
                                        </View>
                                        <Icon name="Next" color={c.sub} size={18} />
                                    </View>
                                    <Figure amount={item.own} title={team ? 'On its own' : undefined} />
                                    {team && <Figure amount={team} title="Including reports" />}
                                </Button>
                            )
                        }}
                    />
                </View>
            </SafeAreaView>
        </ScreenModal>
    )
}
