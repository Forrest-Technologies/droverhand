import { Pending } from './Feedback'
import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useState, useEffect } from 'react'
import { FlatList, SafeAreaView, View } from 'react-native'
import { type Bot, type Thread, type Request, failure } from './client'
import { Button, Face, Row, T, s, Problem, Icon } from './ui'
import { useTheme } from './theme'

type Props = { request: Request; manage: boolean; bots: Bot[]; show: (thread: Thread) => void }
type Amount = { cost: string; input: string; output: string; excluded?: string }
type Total = {
    isYours?: boolean
    id: string
    name: string
    isRemoved: boolean
    depth: number
    model: string
    own: Amount
    team?: Amount
}
type Run = { id: string; threadId: string; at: string; place: string; own: Amount }
type Period = { id: string; name: string }
type Data = { periods?: Period[]; rows: (Total | Run)[]; unopened?: string; empty?: boolean; memory?: Amount }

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
        <View style={{ gap: 3 }}>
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
    const [selected, select] = useState<Total>()
    const [result, update] = useState<Data>()
    const [error, fail] = useState('')
    const [refresh, reload] = useState(0)
    const [opening, setOpening] = useState(false)
    const back = () => {
        if (selected) select(undefined)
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
                            title={selected ? 'Back to usage' : 'Back to settings'}
                            press={back}
                            disabled={opening}
                        />
                        <View style={s.fill}>
                            <T kind="name" one>
                                {selected?.name || 'Usage'}
                            </T>
                            <T kind="sub" one>
                                {scope}
                            </T>
                        </View>
                        <Button
                            title="Refresh usage"
                            icon="↻"
                            press={() => reload((v) => v + 1)}
                            disabled={opening || (!result && !error)}
                        />
                    </View>
                    <FlatList
                        key={selected?.id || 'crew'}
                        data={result?.empty ? [] : (result?.rows ?? [])}
                        keyExtractor={(row) => row.id}
                        contentContainerStyle={[s.inset, c.settings?.inset]}
                        ListHeaderComponent={
                            <View style={s.group}>
                                <T kind="sub">Period in {zone}</T>
                                <View style={[s.row, { flexWrap: 'wrap', gap: 3 }]}>
                                    {periods.map((v) => (
                                        <Button
                                            key={v.id}
                                            title={v.name}
                                            press={() => pick(v.id)}
                                            active={v.id === period}
                                            disabled={opening}
                                            style={{ paddingHorizontal: 9 }}
                                        />
                                    ))}
                                </View>
                                {!!selected && <T kind="name">Most expensive runs</T>}
                                {!!error && <Problem text={error} />}
                                {!!result?.unopened && <T>{result.unopened}</T>}
                            </View>
                        }
                        ListFooterComponent={result?.memory && !selected ? (
                            <View style={[s.panel, { backgroundColor: c.panel }]}>
                                <T kind="name">Memory</T>
                                <T kind="sub">Used by memory through this space’s connections. It isn’t counted for any bot.</T>
                                <Figure amount={result.memory} />
                            </View>
                        ) : undefined}
                        ListEmptyComponent={
                            error || (result?.memory && !selected) ? undefined : !result ? (
                                <Pending>Loading usage…</Pending>
                            ) : selected ? (
                                <T>No runs you can open for this bot in this period.</T>
                            ) : (
                                <T>No model calls in this period.</T>
                            )
                        }
                        renderItem={({ item }) => {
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
